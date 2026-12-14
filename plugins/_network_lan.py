"""
Moteur réseau local pour JARVIS (Mac / Windows / Linux).

Couvre les 3 axes :
1. Découverte & cartographie du réseau local (ping sweep /24, table ARP,
   résolution DNS/hostname, préfixes constructeurs MAC, services Bonjour/mDNS,
   détection de ports/services et alerte nouveaux appareils).
2. Contrôle des PC / Mac sur le réseau (Wake-on-LAN, exécution SSH non-interactive,
   registre d'appareils persisté via memory.config_manager).
3. Contrôle d'équipements & domotique locale (Home Assistant REST API,
   Tuya / Smart Life via tinytuya, MQTT via paho-mqtt, imprimantes réseau CUPS/IPP).
"""

from __future__ import annotations

import ipaddress
import os
import platform
import re
import socket
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

from memory import config_manager

_CONFIG_NS = "network_lan"
_LOCK = threading.Lock()

# Ports courants pour identifier le rôle d'un appareil sur le LAN
_COMMON_PORTS: dict[int, str] = {
    22: "SSH",
    80: "HTTP",
    443: "HTTPS",
    445: "SMB (Partage Windows/Mac)",
    548: "AFP (Mac)",
    554: "RTSP (Caméra)",
    631: "IPP (Imprimante)",
    1883: "MQTT",
    3389: "RDP (Bureau à distance)",
    5000: "UPnP / Synology / AirPlay",
    5900: "VNC",
    7000: "AirPlay",
    8008: "Chromecast",
    8009: "Chromecast TLS",
    8080: "HTTP Alt",
    8123: "Home Assistant",
    9100: "Imprimante RAW",
}

# Quelques préfixes MAC (OUI) fréquents pour enrichir la lisibilité sans base externe
_OUI_HINTS: dict[str, str] = {
    "00:1a:2b": "Cisco",
    "00:50:56": "VMware",
    "08:00:27": "VirtualBox",
    "18:fe:34": "Espressif (IoT/ESP)",
    "24:0a:c4": "Espressif (IoT/ESP)",
    "2c:f4:32": "Espressif (IoT/ESP)",
    "30:ae:a4": "Espressif (IoT/ESP)",
    "5c:cf:7f": "Espressif (IoT/ESP)",
    "a4:cf:12": "Espressif (IoT/ESP)",
    "dc:a6:32": "Raspberry Pi",
    "b8:27:eb": "Raspberry Pi",
    "e4:5f:01": "Raspberry Pi",
    "00:17:88": "Philips Hue",
    "ec:b5:fa": "Philips Hue",
    "54:2a:1b": "Sonos",
    "b8:e9:37": "Sonos",
    "94:9f:3e": "Sonos",
    "f0:ef:86": "Google / Nest",
    "54:60:09": "Google / Chromecast",
    "d4:f5:47": "Google / Nest",
    "00:11:32": "Synology",
    "3c:37:86": "Netgear",
    "c0:56:27": "Belkin",
    "50:c7:bf": "TP-Link",
    "b0:be:76": "TP-Link",
    "14:eb:b6": "TP-Link",
    "f4:f5:d8": "Google",
    "3c:22:fb": "Apple",
    "a8:5b:78": "Apple",
    "f0:18:98": "Apple",
    "bc:d0:74": "Apple",
    "d0:81:7a": "Apple",
    "70:85:c2": "ASRock / PC",
    "00:d8:61": "MSI / PC",
    "d8:bb:c1": "MSI / PC",
    "e0:d5:5e": "Giga-Byte / PC",
    "1c:1b:0d": "Giga-Byte / PC",
    "f8:b1:56": "Dell",
    "d4:be:d9": "Dell",
    "3c:fd:fe": "Intel",
    "a0:36:9f": "Intel",
    "c8:5b:76": "Lenovo",
    "00:15:5d": "Microsoft Hyper-V",
}


def _load_cfg() -> dict:
    with _LOCK:
        cfg = config_manager.get_plugin_config(_CONFIG_NS) or {}
        return dict(cfg)


def _save_cfg(updates: dict) -> None:
    with _LOCK:
        config_manager.save_plugin_config(_CONFIG_NS, updates)


def _normalize_mac(mac: str) -> str:
    cleaned = re.sub(r"[^0-9a-fA-F]", "", mac or "")
    if len(cleaned) != 12:
        return (mac or "").strip().lower()
    return ":".join(cleaned[i : i + 2] for i in range(0, 12, 2)).lower()


def _vendor_from_mac(mac: str) -> str:
    norm = _normalize_mac(mac)
    if len(norm) >= 8:
        return _OUI_HINTS.get(norm[:8], "")
    return ""


def get_local_ip_and_subnet() -> tuple[str, str]:
    """Retourne (ip_locale, reseau_cidr) ex: ('192.168.1.42', '192.168.1.0/24')."""
    local_ip = "127.0.0.1"
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.5)
        s.connect(("8.8.8.8", 80))
        local_ip = s.getsockname()[0]
        s.close()
    except Exception:
        try:
            local_ip = socket.gethostbyname(socket.gethostname())
        except Exception:
            pass

    try:
        net = ipaddress.IPv4Network(f"{local_ip}/24", strict=False)
        return local_ip, str(net)
    except Exception:
        return local_ip, "192.168.1.0/24"


def ping_host(ip: str, timeout_ms: int = 450) -> tuple[bool, float | None]:
    """Ping un hôte et retourne (en_ligne, latence_ms)."""
    sys_name = platform.system()
    if sys_name == "Darwin":
        cmd = ["ping", "-c", "1", "-W", str(timeout_ms), ip]
    elif sys_name == "Windows":
        cmd = ["ping", "-n", "1", "-w", str(timeout_ms), ip]
    else:
        sec = max(1, int(round(timeout_ms / 1000.0)))
        cmd = ["ping", "-c", "1", "-W", str(sec), ip]

    t0 = time.monotonic()
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=max(2.0, timeout_ms / 1000.0 + 1.0),
        )
        elapsed = round((time.monotonic() - t0) * 1000.0, 1)
        if res.returncode == 0:
            m = re.search(r"time[=<]\s*([\d.]+)\s*ms", res.stdout)
            if m:
                elapsed = float(m.group(1))
            return True, elapsed
        return False, None
    except Exception:
        return False, None


def _read_arp_table() -> dict[str, dict]:
    """Lit la table ARP du système et retourne {ip: {'mac': ..., 'hostname': ...}}."""
    entries: dict[str, dict] = {}
    try:
        res = subprocess.run(["arp", "-a"], capture_output=True, text=True, timeout=5)
        output = res.stdout or ""
    except Exception:
        return entries

    # Format macOS/Linux: hostname (192.168.1.1) at aa:bb:cc:dd:ee:ff on en0 ...
    # Format Windows:     192.168.1.1          aa-bb-cc-dd-ee-ff     dynamic
    for line in output.splitlines():
        ip_m = re.search(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b", line)
        mac_m = re.search(r"\b([0-9a-fA-F]{1,2}[:-]){5}[0-9a-fA-F]{1,2}\b", line)
        if not ip_m or not mac_m:
            continue
        ip = ip_m.group(1)
        if ip.endswith(".255") or ip.startswith("224.") or ip.startswith("239."):
            continue
        raw_mac = mac_m.group(0)
        # Normaliser les octets courts type 0:1a:2:3:4:5 (fréquent sur macOS arp -a)
        parts = re.split(r"[:-]", raw_mac)
        if len(parts) == 6:
            mac = ":".join(p.zfill(2).lower() for p in parts)
        else:
            mac = _normalize_mac(raw_mac)
        if mac in ("ff:ff:ff:ff:ff:ff", "00:00:00:00:00:00"):
            continue
        host = ""
        host_m = re.match(r"^\s*([^\s(]+)\s+\(", line)
        if host_m and host_m.group(1) not in ("?", ""):
            host = host_m.group(1)
        entries[ip] = {"mac": mac, "hostname": host}
    return entries


def check_ports(ip: str, ports: list[int] | None = None, timeout: float = 0.25) -> list[tuple[int, str]]:
    """Teste une liste de ports TCP sur `ip` et retourne [(port, label), ...]."""
    target_ports = ports or list(_COMMON_PORTS.keys())
    open_ports: list[tuple[int, str]] = []

    def _probe(p: int) -> tuple[int, str] | None:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            if s.connect_ex((ip, p)) == 0:
                return (p, _COMMON_PORTS.get(p, f"TCP/{p}"))
        except Exception:
            pass
        finally:
            try:
                s.close()
            except Exception:
                pass
        return None

    with ThreadPoolExecutor(max_workers=min(24, len(target_ports))) as pool:
        for res in pool.map(_probe, target_ports):
            if res:
                open_ports.append(res)
    open_ports.sort(key=lambda x: x[0])
    return open_ports


def discover_mdns(timeout_sec: float = 2.0) -> list[str]:
    """Découvre les types de services Bonjour/mDNS annoncés sur le LAN (macOS dns-sd)."""
    if platform.system() != "Darwin":
        return []
    services: set[str] = set()
    try:
        proc = subprocess.Popen(
            ["dns-sd", "-B", "_services._dns-sd._udp", "local."],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            out, _ = proc.communicate(timeout=timeout_sec)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                out, _ = proc.communicate(timeout=1.0)
            except Exception:
                proc.kill()
                out = ""
        for line in (out or "").splitlines():
            m = re.search(r"(_[a-zA-Z0-9-]+\._(?:tcp|udp))", line)
            if m:
                services.add(m.group(1))
    except Exception:
        pass
    return sorted(services)


def scan_network(probe_ports: bool = True) -> dict:
    """
    Scanne le sous-réseau local (/24), enrichit via ARP, DNS inverse,
    constructeur MAC et ports ouverts, puis compare avec les appareils connus.
    """
    local_ip, cidr = get_local_ip_and_subnet()
    net = ipaddress.IPv4Network(cidr, strict=False)
    hosts = [str(h) for h in net.hosts()]

    alive: dict[str, float | None] = {}
    with ThreadPoolExecutor(max_workers=64) as pool:
        futs = {pool.submit(ping_host, ip, 380): ip for ip in hosts}
        for fut in as_completed(futs):
            ip = futs[fut]
            try:
                ok, rtt = fut.result()
                if ok:
                    alive[ip] = rtt
            except Exception:
                pass

    arp_map = _read_arp_table()
    all_ips = sorted(
        set(alive.keys()) | set(arp_map.keys()) | {local_ip},
        key=lambda x: ipaddress.IPv4Address(x),
    )

    cfg = _load_cfg()
    known_macs: dict = cfg.get("known_devices", {}) or {}
    saved_aliases: dict = cfg.get("saved_devices", {}) or {}

    # Index alias par IP et par MAC
    alias_by_ip: dict[str, str] = {}
    alias_by_mac: dict[str, str] = {}
    for alias, info in saved_aliases.items():
        if isinstance(info, dict):
            if info.get("ip"):
                alias_by_ip[info["ip"]] = alias
            if info.get("mac"):
                alias_by_mac[_normalize_mac(info["mac"])] = alias

    devices: list[dict] = []
    new_devices: list[dict] = []

    def _inspect(ip: str) -> dict:
        arp_info = arp_map.get(ip, {})
        mac = arp_info.get("mac", "")
        hostname = arp_info.get("hostname", "")
        if not hostname:
            try:
                hostname = socket.gethostbyaddr(ip)[0]
            except Exception:
                hostname = ""
        vendor = _vendor_from_mac(mac) if mac else ""
        ports = check_ports(ip, timeout=0.22) if (probe_ports and (ip in alive or ip == local_ip)) else []
        alias = alias_by_mac.get(mac, "") or alias_by_ip.get(ip, "")
        is_self = ip == local_ip
        return {
            "ip": ip,
            "mac": mac,
            "hostname": hostname,
            "vendor": vendor,
            "alias": alias,
            "rtt_ms": alive.get(ip),
            "online": (ip in alive) or is_self,
            "is_self": is_self,
            "ports": ports,
        }

    with ThreadPoolExecutor(max_workers=16) as pool:
        devices = list(pool.map(_inspect, all_ips))

    now_iso = datetime.now().strftime("%Y-%m-%d %H:%M")
    updated_known = dict(known_macs)
    for dev in devices:
        key = dev["mac"] or dev["ip"]
        if key not in updated_known:
            dev["is_new"] = True
            new_devices.append(dev)
            updated_known[key] = {
                "ip": dev["ip"],
                "hostname": dev["hostname"],
                "vendor": dev["vendor"],
                "first_seen": now_iso,
                "last_seen": now_iso,
            }
        else:
            dev["is_new"] = False
            updated_known[key]["ip"] = dev["ip"]
            if dev["hostname"]:
                updated_known[key]["hostname"] = dev["hostname"]
            updated_known[key]["last_seen"] = now_iso

    mdns_services = discover_mdns(timeout_sec=1.6)
    _save_cfg({"known_devices": updated_known, "last_scan": now_iso})

    return {
        "local_ip": local_ip,
        "subnet": cidr,
        "devices": devices,
        "new_devices": new_devices,
        "mdns_services": mdns_services,
        "timestamp": now_iso,
    }


def format_scan_report(scan: dict) -> str:
    """Formate le résultat du scan pour l'affichage dans le panneau HUD."""
    lines = [
        f"Sous-réseau : {scan['subnet']}  |  Hôte JARVIS : {scan['local_ip']}",
        f"Appareils détectés : {len(scan['devices'])}  |  Scan : {scan['timestamp']}",
    ]
    if scan.get("new_devices"):
        lines.append(f"⚠️  NOUVEAUX APPAREILS DÉTECTÉS : {len(scan['new_devices'])}")
    lines.append("")

    for d in scan["devices"]:
        tags = []
        if d["is_self"]:
            tags.append("CE MAC (JARVIS)")
        if d.get("alias"):
            tags.append(f"ALIAS: {d['alias']}")
        if d.get("is_new"):
            tags.append("NOUVEAU")
        state = f"EN LIGNE ({d['rtt_ms']} ms)" if d["rtt_ms"] is not None else ("LOCAL" if d["is_self"] else "ARP CACHE")
        header = f"• {d['ip']}  [{state}]"
        if tags:
            header += f"  — {' | '.join(tags)}"
        lines.append(header)

        meta = []
        if d["hostname"]:
            meta.append(f"Nom: {d['hostname']}")
        if d["mac"]:
            meta.append(f"MAC: {d['mac']}")
        if d["vendor"]:
            meta.append(f"Fabricant: {d['vendor']}")
        if meta:
            lines.append("  " + "  |  ".join(meta))

        if d["ports"]:
            p_str = ", ".join(f"{p} ({lbl})" for p, lbl in d["ports"])
            lines.append(f"  Services : {p_str}")
        lines.append("")

    if scan.get("mdns_services"):
        lines.append("Services Bonjour / mDNS détectés sur le réseau :")
        lines.append("  " + ", ".join(scan["mdns_services"]))

    return "\n".join(lines)


def _resolve_target(target: str) -> tuple[str, str, dict]:
    """Résout un alias, une IP ou une MAC vers (ip, mac, saved_info)."""
    t = (target or "").strip()
    cfg = _load_cfg()
    saved = cfg.get("saved_devices", {}) or {}
    if t in saved and isinstance(saved[t], dict):
        info = saved[t]
        return info.get("ip", ""), _normalize_mac(info.get("mac", "")), info

    # Recherche insensible à la casse dans les alias
    for alias, info in saved.items():
        if alias.lower() == t.lower() and isinstance(info, dict):
            return info.get("ip", ""), _normalize_mac(info.get("mac", "")), info

    # MAC directe ?
    if re.match(r"^([0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}$", t):
        return "", _normalize_mac(t), {}

    # IP directe ou hostname ?
    ip = t
    if not re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", t):
        try:
            ip = socket.gethostbyname(t)
        except Exception:
            ip = t

    arp = _read_arp_table()
    mac = arp.get(ip, {}).get("mac", "")
    return ip, mac, {}


def register_device(alias: str, ip: str = "", mac: str = "", ssh_user: str = "", ssh_port: int = 22) -> dict:
    """Enregistre un appareil réseau avec un alias simple."""
    clean_alias = (alias or "").strip()
    if not clean_alias:
        raise ValueError("Alias manquant.")

    resolved_ip = ip.strip()
    resolved_mac = _normalize_mac(mac) if mac else ""
    if resolved_ip and not resolved_mac:
        arp = _read_arp_table()
        resolved_mac = arp.get(resolved_ip, {}).get("mac", "")

    cfg = _load_cfg()
    saved = dict(cfg.get("saved_devices", {}) or {})
    entry = dict(saved.get(clean_alias, {}) or {})
    if resolved_ip:
        entry["ip"] = resolved_ip
    if resolved_mac:
        entry["mac"] = resolved_mac
    if ssh_user:
        entry["ssh_user"] = ssh_user.strip()
    if ssh_port:
        entry["ssh_port"] = int(ssh_port)
    entry["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")

    saved[clean_alias] = entry
    _save_cfg({"saved_devices": saved})
    return entry


def list_saved_devices() -> dict:
    cfg = _load_cfg()
    return dict(cfg.get("saved_devices", {}) or {})


def wake_on_lan(target: str) -> tuple[bool, str]:
    """Envoie un paquet magique Wake-on-LAN à une MAC, une IP connue ou un alias."""
    ip, mac, _ = _resolve_target(target)
    if not mac:
        return False, (
            f"Impossible de trouver l'adresse MAC pour '{target}'. "
            "Lance d'abord un scan réseau ou fournis l'adresse MAC (ex: AA:BB:CC:DD:EE:FF)."
        )

    hex_mac = re.sub(r"[^0-9a-fA-F]", "", mac)
    if len(hex_mac) != 12:
        return False, f"Adresse MAC invalide : {mac}"

    payload = b"\xff" * 6 + bytes.fromhex(hex_mac) * 16
    local_ip, cidr = get_local_ip_and_subnet()
    net = ipaddress.IPv4Network(cidr, strict=False)
    broadcasts = ["255.255.255.255", str(net.broadcast_address)]

    sent_to = []
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for bcast in broadcasts:
            for port in (9, 7):
                try:
                    sock.sendto(payload, (bcast, port))
                    sent_to.append(f"{bcast}:{port}")
                except Exception:
                    pass
    finally:
        sock.close()

    if not sent_to:
        return False, f"Échec de l'envoi du paquet Wake-on-LAN pour {mac}."
    return True, f"Paquet Wake-on-LAN envoyé à {mac} (cible {target or ip}) via {', '.join(sent_to)}."


def ssh_command(target: str, command: str, user: str = "", port: int = 22, timeout: int = 10) -> tuple[bool, str]:
    """Exécute une commande SSH non-interactive (BatchMode=yes) sur un poste du LAN."""
    if not command or not command.strip():
        return False, "Aucune commande SSH fournie."

    ip, _, info = _resolve_target(target)
    host = ip or target
    ssh_user = user.strip() or info.get("ssh_user", "") or os.getenv("USER", "")
    ssh_port = int(port or info.get("ssh_port", 22) or 22)

    dest = f"{ssh_user}@{host}" if ssh_user else host
    cmd = [
        "ssh",
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=5",
        "-o", "StrictHostKeyChecking=accept-new",
        "-p", str(ssh_port),
        dest,
        command,
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        out = (res.stdout or "").strip()
        err = (res.stderr or "").strip()
        if res.returncode == 0:
            return True, out or "(commande exécutée sans sortie)"
        return False, f"Erreur SSH (code {res.returncode}) : {err or out}"
    except subprocess.TimeoutExpired:
        return False, f"Délai dépassé ({timeout}s) lors de la commande SSH sur {dest}."
    except Exception as e:
        return False, f"Échec SSH : {e}"


def get_printers() -> str:
    """Liste les imprimantes réseau et locales connues par CUPS/IPP."""
    if platform.system() == "Windows":
        try:
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "Get-Printer | Format-Table Name,PortName,PrinterStatus -AutoSize"],
                capture_output=True, text=True, timeout=8,
            )
            return (res.stdout or res.stderr or "Aucune imprimante trouvée.").strip()
        except Exception as e:
            return f"Erreur imprimantes : {e}"

    try:
        res = subprocess.run(["lpstat", "-p", "-v"], capture_output=True, text=True, timeout=6)
        out = (res.stdout or "").strip()
        err = (res.stderr or "").strip()
        if out:
            return out
        return err or "Aucune imprimante configurée dans CUPS."
    except Exception as e:
        return f"Erreur lpstat : {e}"


def list_printer_names() -> list[str]:
    """Retourne la liste des noms d'imprimantes CUPS disponibles."""
    if platform.system() == "Windows":
        return []
    try:
        res = subprocess.run(["lpstat", "-a"], capture_output=True, text=True, timeout=5)
        names: list[str] = []
        for line in (res.stdout or "").splitlines():
            parts = line.strip().split()
            if parts:
                names.append(parts[0])
        return names
    except Exception:
        return []


def _resolve_printer_name(requested: str) -> str:
    """Résout un nom d'imprimante (partiel ou exact) ou retourne l'imprimante par défaut."""
    names = list_printer_names()
    req = (requested or "").strip()
    if req:
        for n in names:
            if n.lower() == req.lower():
                return n
        for n in names:
            if req.lower() in n.lower():
                return n
        return req

    try:
        res = subprocess.run(["lpstat", "-d"], capture_output=True, text=True, timeout=4)
        out = (res.stdout or "").strip()
        if ":" in out:
            candidate = out.split(":", 1)[1].strip()
            if candidate:
                return candidate
    except Exception:
        pass
    return names[0] if names else ""


def print_document(
    printer: str = "",
    file_path: str = "",
    text: str = "",
    copies: int = 1,
    test_page: bool = False,
) -> tuple[bool, str]:
    """
    Lance une impression sur une imprimante locale ou réseau (CUPS `lp` sur macOS/Linux).
    Si `test_page=True` (ou ni `file_path` ni `text` fourni), imprime une page de test JARVIS.
    """
    import tempfile

    if platform.system() == "Windows":
        return False, "L'impression directe via JARVIS n'est actuellement prise en charge que sur macOS/Linux (CUPS)."

    # Si l'utilisateur donne directement une IP d'imprimante réseau (port 9100 RAW) non ajoutée dans CUPS
    if printer and re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", printer.strip()):
        ip_printer = printer.strip()
        if test_page or (not file_path and not text):
            local_ip, _ = get_local_ip_and_subnet()
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            payload_txt = (
                "========================================\r\n"
                "        JARVIS - PAGE DE TEST RESEAU    \r\n"
                "========================================\r\n"
                f"Date       : {now_str}\r\n"
                f"Imprimante : {ip_printer} (RAW 9100)\r\n"
                f"Hote       : {local_ip}\r\n"
                "Statut     : Connexion reseau OK\r\n"
                "========================================\r\n\f"
            )
            try:
                with socket.create_connection((ip_printer, 9100), timeout=4) as s:
                    s.sendall(payload_txt.encode("utf-8", errors="replace"))
                return True, f"Page de test envoyée directement à l'imprimante réseau {ip_printer} (port 9100)."
            except Exception as e:
                return False, f"Impossible d'envoyer l'impression sur {ip_printer}:9100 : {e}"

    target_printer = _resolve_printer_name(printer)
    if not target_printer:
        return False, (
            "Aucune imprimante n'est configurée dans macOS/CUPS. "
            "Ajoute ton imprimante dans Réglages Système > Imprimantes et scanners, "
            "ou donne son adresse IP pour tenter un envoi direct."
        )

    temp_path = ""
    src_path = ""
    try:
        if file_path:
            expanded = os.path.expanduser(file_path.strip())
            if not os.path.isfile(expanded):
                return False, f"Fichier introuvable pour impression : {expanded}"
            src_path = expanded
        else:
            if test_page or not text:
                local_ip, _ = get_local_ip_and_subnet()
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                content = (
                    "==================================================\n"
                    "           J.A.R.V.I.S. — TEST D'IMPRESSION       \n"
                    "==================================================\n\n"
                    f"Date / Heure   : {now_str}\n"
                    f"Imprimante     : {target_printer}\n"
                    f"Machine hôte   : {platform.node()} ({local_ip})\n"
                    "Système        : Impression CUPS / IPP vérifiée\n\n"
                    "Si vous lisez cette page, la liaison entre\n"
                    "JARVIS et votre imprimante fonctionne parfaitement.\n"
                    "==================================================\n"
                )
            else:
                content = text
            with tempfile.NamedTemporaryFile("w", suffix=".txt", encoding="utf-8", delete=False) as tf:
                tf.write(content)
                temp_path = tf.name
            src_path = temp_path

        n_copies = max(1, min(20, int(copies or 1)))
        cmd = ["lp", "-d", target_printer, "-n", str(n_copies), src_path]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=12)
        out = (res.stdout or "").strip()
        err = (res.stderr or "").strip()
        if res.returncode == 0:
            return True, f"Impression lancée sur '{target_printer}' ({out or 'tâche envoyée'})."
        return False, f"Échec de l'impression sur '{target_printer}' : {err or out}"
    except Exception as e:
        return False, f"Erreur d'impression : {e}"
    finally:
        if temp_path and os.path.exists(temp_path):
            try:
                os.unlink(temp_path)
            except Exception:
                pass


def configure_iot(
    ha_url: str = "",
    ha_token: str = "",
    mqtt_broker: str = "",
    mqtt_port: int = 1883,
    mqtt_user: str = "",
    mqtt_password: str = "",
) -> dict:
    """Enregistre la configuration domotique locale dans config_manager."""
    updates: dict = {}
    if ha_url:
        updates["ha_url"] = ha_url.strip().rstrip("/")
    if ha_token:
        updates["ha_token"] = ha_token.strip()
    if mqtt_broker:
        updates["mqtt_broker"] = mqtt_broker.strip()
        updates["mqtt_port"] = int(mqtt_port or 1883)
    if mqtt_user:
        updates["mqtt_user"] = mqtt_user.strip()
    if mqtt_password:
        updates["mqtt_password"] = mqtt_password
    if updates:
        _save_cfg(updates)
    return _load_cfg()


def home_assistant_call(entity_id: str = "", service: str = "toggle", domain: str = "") -> tuple[bool, str]:
    """Interroge ou pilote Home Assistant sur le réseau local."""
    import requests

    cfg = _load_cfg()
    ha_url = cfg.get("ha_url", "")
    ha_token = cfg.get("ha_token", "")
    if not ha_url or not ha_token:
        return False, "Home Assistant n'est pas configuré (ha_url et ha_token requis)."

    headers = {"Authorization": f"Bearer {ha_token}", "Content-Type": "application/json"}
    try:
        if not entity_id:
            r = requests.get(f"{ha_url}/api/states", headers=headers, timeout=6)
            r.raise_for_status()
            states = r.json()
            lines = [f"• {s.get('entity_id')} : {s.get('state')}" for s in states[:40]]
            return True, "\n".join(lines) or "Aucune entité Home Assistant."

        dom = domain or (entity_id.split(".")[0] if "." in entity_id else "homeassistant")
        srv = service or "toggle"
        r = requests.post(
            f"{ha_url}/api/services/{dom}/{srv}",
            headers=headers,
            json={"entity_id": entity_id},
            timeout=6,
        )
        r.raise_for_status()
        return True, f"Home Assistant : {dom}.{srv} exécuté sur {entity_id}."
    except Exception as e:
        return False, f"Erreur Home Assistant : {e}"


def mqtt_publish(topic: str, payload: str, broker: str = "", port: int = 1883) -> tuple[bool, str]:
    """Publie un message MQTT sur un broker local (Tasmota, Zigbee2MQTT, imprimante 3D...)."""
    try:
        import paho.mqtt.publish as publish
    except ImportError:
        return False, "Le paquet paho-mqtt n'est pas installé."

    cfg = _load_cfg()
    host = broker.strip() or cfg.get("mqtt_broker", "")
    if not host:
        return False, "Aucun broker MQTT configuré ou fourni."
    p = int(port or cfg.get("mqtt_port", 1883) or 1883)
    auth = None
    if cfg.get("mqtt_user"):
        auth = {"username": cfg["mqtt_user"], "password": cfg.get("mqtt_password", "")}

    try:
        publish.single(topic, payload=payload, hostname=host, port=p, auth=auth)
        return True, f"Message MQTT envoyé sur {host}:{p} [{topic}] -> {payload}"
    except Exception as e:
        return False, f"Erreur MQTT : {e}"


def tuya_control(device_id: str, ip: str, local_key: str, action: str = "status", switch_index: int = 1) -> tuple[bool, str]:
    """Pilote une prise ou ampoule Tuya / Smart Life en local sans cloud."""
    try:
        import tinytuya
    except ImportError:
        return False, "Le paquet tinytuya n'est pas installé."

    if not device_id or not ip or not local_key:
        return False, "device_id, ip et local_key sont requis pour Tuya local."

    try:
        dev = tinytuya.OutletDevice(dev_id=device_id, address=ip, local_key=local_key, version=3.3)
        act = (action or "status").lower()
        if act in ("on", "allumer", "turn_on"):
            dev.turn_on(switch=switch_index)
            return True, f"Appareil Tuya {ip} allumé (switch {switch_index})."
        if act in ("off", "eteindre", "éteindre", "turn_off"):
            dev.turn_off(switch=switch_index)
            return True, f"Appareil Tuya {ip} éteint (switch {switch_index})."
        data = dev.status()
        return True, f"État Tuya {ip} : {data}"
    except Exception as e:
        return False, f"Erreur Tuya local : {e}"


# ── Wi-Fi (macOS) & Passerelle ────────────────────────────────────────────────

def _detect_wifi_interface() -> str:
    """Détecte l'interface Wi-Fi sur macOS (généralement en0)."""
    if platform.system() != "Darwin":
        return "en0"
    try:
        res = subprocess.run(["networksetup", "-listallhardwareports"], capture_output=True, text=True, timeout=5)
        lines = (res.stdout or "").splitlines()
        for i, line in enumerate(lines):
            if "Wi-Fi" in line or "AirPort" in line:
                for j in range(i + 1, min(i + 4, len(lines))):
                    m = re.search(r"Device:\s*(\S+)", lines[j])
                    if m:
                        return m.group(1)
    except Exception:
        pass
    return "en0"


def get_gateway_ip() -> str:
    """Retourne l'IP du routeur / passerelle par défaut."""
    sys_name = platform.system()
    try:
        if sys_name == "Darwin":
            res = subprocess.run(["route", "-n", "get", "default"], capture_output=True, text=True, timeout=4)
            m = re.search(r"gateway:\s*(\d{1,3}(?:\.\d{1,3}){3})", res.stdout or "")
            if m:
                return m.group(1)
        elif sys_name == "Linux":
            res = subprocess.run(["ip", "route", "show", "default"], capture_output=True, text=True, timeout=4)
            m = re.search(r"default via\s+(\d{1,3}(?:\.\d{1,3}){3})", res.stdout or "")
            if m:
                return m.group(1)
    except Exception:
        pass
    local_ip, _ = get_local_ip_and_subnet()
    parts = local_ip.split(".")
    if len(parts) == 4 and local_ip != "127.0.0.1":
        return f"{parts[0]}.{parts[1]}.{parts[2]}.1"
    return ""


def get_wifi_status() -> dict:
    """Retourne l'état Wi-Fi actuel (connecté, SSID, interface, IP locale, passerelle)."""
    local_ip, subnet = get_local_ip_and_subnet()
    gateway = get_gateway_ip()
    iface = _detect_wifi_interface()
    ssid = ""
    power = "unknown"

    if platform.system() == "Darwin":
        try:
            pwr = subprocess.run(["networksetup", "-getairportpower", iface], capture_output=True, text=True, timeout=4)
            if "On" in (pwr.stdout or ""):
                power = "on"
            elif "Off" in (pwr.stdout or ""):
                power = "off"
        except Exception:
            pass

        try:
            res = subprocess.run(["networksetup", "-getairportnetwork", iface], capture_output=True, text=True, timeout=4)
            out = (res.stdout or "").strip()
            m = re.search(r"Current Wi-Fi Network:\s*(.+)$", out)
            if m:
                ssid = m.group(1).strip()
        except Exception:
            pass

        if not ssid:
            try:
                res2 = subprocess.run(["ipconfig", "getsummary", iface], capture_output=True, text=True, timeout=4)
                m2 = re.search(r"\bSSID\s*:\s*(.+)", res2.stdout or "")
                if m2:
                    val = m2.group(1).strip()
                    if val and "<redacted>" not in val.lower():
                        ssid = val
            except Exception:
                pass

    connected = bool(local_ip and local_ip != "127.0.0.1") and power != "off"
    return {
        "connected": connected,
        "power": power,
        "interface": iface,
        "ssid": ssid or ("Connecté (SSID masqué par macOS)" if connected else "Non connecté"),
        "local_ip": local_ip,
        "subnet": subnet,
        "gateway": gateway,
    }


def connect_wifi(ssid: str, password: str = "") -> tuple[bool, str]:
    """Connecte le Mac (et donc JARVIS) à un réseau Wi-Fi donné."""
    if platform.system() != "Darwin":
        return False, "La connexion Wi-Fi automatique via networksetup est disponible uniquement sur macOS."
    target_ssid = (ssid or "").strip()
    if not target_ssid:
        return False, "Indique le nom du réseau Wi-Fi (SSID)."

    iface = _detect_wifi_interface()
    try:
        subprocess.run(["networksetup", "-setairportpower", iface, "on"], capture_output=True, text=True, timeout=5)
        cmd = ["networksetup", "-setairportnetwork", iface, target_ssid]
        if password:
            cmd.append(password)
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        out = (res.stdout or "").strip()
        err = (res.stderr or "").strip()
        if res.returncode == 0 and "Failed" not in out and "Error" not in out and "Could not find" not in out:
            st = get_wifi_status()
            return True, f"Connecté au Wi-Fi '{target_ssid}' (IP locale : {st['local_ip']}, passerelle : {st['gateway']})."
        return False, f"Impossible de se connecter à '{target_ssid}' : {err or out}"
    except Exception as e:
        return False, f"Erreur connexion Wi-Fi : {e}"


# ── Serveur local de streaming caméra (MJPEG via OpenCV) ──────────────────────

_CAM_SERVER_PORT: int | None = None
_CAM_SERVER_LOCK = threading.Lock()


def save_camera_stream(ip: str, stream_url: str) -> None:
    """Enregistre l'URL RTSP/HTTP d'une caméra pour une IP donnée."""
    cfg = _load_cfg()
    streams = dict(cfg.get("camera_streams", {}) or {})
    streams[ip.strip()] = stream_url.strip()
    _save_cfg({"camera_streams": streams})


def get_camera_streams() -> dict[str, str]:
    cfg = _load_cfg()
    return dict(cfg.get("camera_streams", {}) or {})


def _candidate_camera_urls(ip: str) -> list[str]:
    return [
        f"rtsp://{ip}:554/",
        f"rtsp://{ip}:554/stream1",
        f"rtsp://{ip}:554/h264Preview_01_main",
        f"rtsp://{ip}:554/live/ch0",
        f"http://{ip}:8080/video",
        f"http://{ip}:81/stream",
        f"http://{ip}/mjpeg",
    ]


def _make_status_jpeg(title: str, subtitle: str = "") -> bytes:
    """Génère une image JPEG d'état quand aucun flux vidéo n'est disponible."""
    try:
        import cv2
        import numpy as np

        img = np.zeros((240, 420, 3), dtype=np.uint8)
        img[:] = (22, 14, 6)  # BGR fond sombre JARVIS
        cv2.rectangle(img, (6, 6), (413, 233), (255, 229, 0), 1)
        cv2.putText(img, title[:38], (18, 108), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (255, 229, 0), 2, cv2.LINE_AA)
        if subtitle:
            cv2.putText(img, subtitle[:48], (18, 145), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (216, 244, 255), 1, cv2.LINE_AA)
        ok, buf = cv2.imencode(".jpg", img)
        if ok:
            return buf.tobytes()
    except Exception:
        pass
    try:
        from io import BytesIO
        from PIL import Image, ImageDraw

        im = Image.new("RGB", (420, 240), (6, 14, 22))
        draw = ImageDraw.Draw(im)
        draw.rectangle([6, 6, 413, 233], outline=(0, 229, 255), width=2)
        draw.text((18, 95), title[:38], fill=(0, 229, 255))
        if subtitle:
            draw.text((18, 130), subtitle[:48], fill=(216, 244, 255))
        bio = BytesIO()
        im.save(bio, format="JPEG", quality=85)
        return bio.getvalue()
    except Exception:
        pass
    return b""


def ensure_camera_server() -> int:
    """Démarre (une seule fois) le mini-serveur HTTP local pour la map et le flux MJPEG."""
    global _CAM_SERVER_PORT
    with _CAM_SERVER_LOCK:
        if _CAM_SERVER_PORT is not None:
            return _CAM_SERVER_PORT

        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from pathlib import Path
        from urllib.parse import parse_qs, urlparse

        class _CamHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def _cors(self):
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")

            def do_GET(self):
                parsed = urlparse(self.path)
                qs = parse_qs(parsed.query)

                if parsed.path in ("/", "/map"):
                    map_file = Path(__file__).resolve().parent.parent / "outputs" / "network_map.html"
                    if not map_file.is_file():
                        self.send_response(404)
                        self.end_headers()
                        self.wfile.write(b"network_map.html introuvable")
                        return
                    data = map_file.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self._cors()
                    self.end_headers()
                    self.wfile.write(data)
                    return

                if parsed.path == "/save_camera":
                    ip = (qs.get("ip", [""])[0] or "").strip()
                    url = (qs.get("url", [""])[0] or "").strip()
                    if ip and url:
                        save_camera_stream(ip, url)
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self._cors()
                        self.end_headers()
                        self.wfile.write(b'{"ok":true}')
                    else:
                        self.send_response(400)
                        self._cors()
                        self.end_headers()
                        self.wfile.write(b'{"ok":false}')
                    return

                if parsed.path == "/stream":
                    ip = (qs.get("ip", [""])[0] or "").strip()
                    req_url = (qs.get("url", [""])[0] or "").strip()

                    try:
                        import cv2
                    except ImportError:
                        self.send_response(503)
                        self.end_headers()
                        self.wfile.write(b"opencv-python requis")
                        return

                    saved = get_camera_streams()
                    candidates: list = []
                    if req_url:
                        candidates.append(0 if req_url in ("0", "webcam") else req_url)
                    elif ip and ip in saved:
                        candidates.append(0 if saved[ip] in ("0", "webcam") else saved[ip])
                    elif ip:
                        candidates.extend(_candidate_camera_urls(ip))

                    cap = None
                    for src in candidates:
                        c = cv2.VideoCapture(src)
                        if c is not None and c.isOpened():
                            ok_f, _ = c.read()
                            if ok_f:
                                cap = c
                                break
                        if c is not None:
                            c.release()

                    if cap is None:
                        jpg = _make_status_jpeg("FLUX CAMERA INDISPONIBLE", f"IP: {ip or 'N/A'} - Renseignez l'URL RTSP/HTTP")
                        self.send_response(200)
                        self.send_header("Content-Type", "image/jpeg")
                        self._cors()
                        self.end_headers()
                        if jpg:
                            self.wfile.write(jpg)
                        return

                    self.send_response(200)
                    self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                    self._cors()
                    self.end_headers()
                    try:
                        while True:
                            ok_f, frame = cap.read()
                            if not ok_f or frame is None:
                                time.sleep(0.05)
                                continue
                            h, w = frame.shape[:2]
                            if w > 720:
                                scale = 720.0 / w
                                frame = cv2.resize(frame, (720, int(h * scale)))
                            ok_j, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 75])
                            if not ok_j:
                                continue
                            jpg_bytes = buf.tobytes()
                            self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\n\r\n")
                            self.wfile.write(jpg_bytes)
                            self.wfile.write(b"\r\n")
                            time.sleep(0.06)
                    except Exception:
                        pass
                    finally:
                        cap.release()
                    return

                self.send_response(404)
                self.end_headers()

        try:
            srv = ThreadingHTTPServer(("127.0.0.1", 8765), _CamHandler)
        except OSError:
            srv = ThreadingHTTPServer(("127.0.0.1", 0), _CamHandler)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        _CAM_SERVER_PORT = port
        return port


# ── Cartographie / Mapping interactif du réseau ───────────────────────────────

def _classify_device(dev: dict, gateway_ip: str) -> str:
    """Classe un appareil : routeur, jarvis, pc, mac, imprimante, camera, iot, autre."""
    if dev.get("is_self"):
        return "jarvis"
    if gateway_ip and dev.get("ip") == gateway_ip:
        return "routeur"
    ports = {p for p, _ in (dev.get("ports") or [])}
    host = (dev.get("hostname") or "").lower()
    vendor = (dev.get("vendor") or "").lower()
    alias = (dev.get("alias") or "").lower()

    if 631 in ports or 9100 in ports or any(k in host + alias for k in ("printer", "imprim", "epson", "canon", "hp", "brother")):
        return "imprimante"
    if 554 in ports or "cam" in host + alias:
        return "camera"
    if 8123 in ports or 1883 in ports or 8008 in ports or 8009 in ports or any(
        k in vendor for k in ("espressif", "hue", "sonos", "google", "tp-link", "raspberry", "belkin")
    ):
        return "iot"
    if 445 in ports or 3389 in ports or any(k in vendor for k in ("dell", "lenovo", "msi", "asrock", "giga-byte", "intel", "microsoft")) or "pc" in alias or "desktop" in host:
        return "pc"
    if 548 in ports or 7000 in ports or "apple" in vendor or "mac" in host + alias:
        return "mac"
    if 22 in ports or 5900 in ports:
        return "pc"
    return "autre"


def build_ascii_map(scan: dict, wifi: dict) -> str:
    """Construit une carte topologique lisible pour le panneau HUD."""
    gw = wifi.get("gateway") or "?"
    ssid = wifi.get("ssid") or "LAN"
    lines = [
        f"╔══════════════════════════════════════════════════════════╗",
        f"║  CARTE RÉSEAU WI-FI : {ssid[:34]:<34} ║",
        f"║  Passerelle / Routeur : {gw:<32} ║",
        f"╚══════════════════════════════════════════════════════════╝",
        "",
        f"  [ROUTEUR / WI-FI] {gw}",
    ]
    devs = scan.get("devices", [])
    for idx, d in enumerate(devs):
        role = _classify_device(d, gw).upper()
        if role == "ROUTEUR":
            continue
        branch = "└──" if idx == len(devs) - 1 else "├──"
        label = d.get("alias") or d.get("hostname") or d.get("vendor") or "Appareil"
        rtt = f" ({d['rtt_ms']} ms)" if d.get("rtt_ms") is not None else ""
        ports_s = ", ".join(lbl for _, lbl in (d.get("ports") or [])[:4])
        extra = f"  [{ports_s}]" if ports_s else ""
        lines.append(f"    {branch} [{role:<10}] {d['ip']:<15}  {label}{rtt}{extra}")
    return "\n".join(lines)


def generate_network_map_html(scan: dict | None = None, open_browser: bool = True) -> tuple[str, dict, dict]:
    """
    Génère une carte réseau interactive (HTML Canvas autonome) dans outputs/network_map.html
    et l'ouvre dans le navigateur par défaut si demandé.
    """
    import json
    from pathlib import Path
    import webbrowser

    wifi = get_wifi_status()
    if scan is None:
        scan = scan_network(probe_ports=True)

    cam_port = ensure_camera_server()
    saved_streams = get_camera_streams()

    gw_ip = wifi.get("gateway") or ""
    nodes = []
    has_gw = False
    for d in scan.get("devices", []):
        role = _classify_device(d, gw_ip)
        if role == "routeur":
            has_gw = True
        nodes.append({
            "id": d["ip"],
            "ip": d["ip"],
            "mac": d.get("mac", ""),
            "hostname": d.get("hostname", ""),
            "vendor": d.get("vendor", ""),
            "alias": d.get("alias", ""),
            "rtt_ms": d.get("rtt_ms"),
            "online": d.get("online", False),
            "is_new": d.get("is_new", False),
            "role": role,
            "stream_url": saved_streams.get(d["ip"], ""),
            "ports": [{"port": p, "label": lbl} for p, lbl in (d.get("ports") or [])],
        })

    if gw_ip and not has_gw:
        nodes.insert(0, {
            "id": gw_ip,
            "ip": gw_ip,
            "mac": "",
            "hostname": "Routeur Wi-Fi",
            "vendor": "Passerelle",
            "alias": "Routeur",
            "rtt_ms": None,
            "online": True,
            "is_new": False,
            "role": "routeur",
            "stream_url": "",
            "ports": [],
        })

    payload_json = json.dumps({
        "wifi": wifi,
        "cam_base": f"http://127.0.0.1:{cam_port}",
        "subnet": scan.get("subnet", ""),
        "timestamp": scan.get("timestamp", ""),
        "nodes": nodes,
    }, ensure_ascii=False)

    html = f"""<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="utf-8" />
<title>JARVIS — Carte Réseau 3D Holographique</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    background:
      radial-gradient(ellipse at 50% 35%, rgba(0, 175, 225, 0.16) 0%, rgba(4, 14, 24, 0.92) 58%, #02070c 100%);
    color: #dff7ff;
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "Segoe UI", sans-serif;
    overflow: hidden;
    height: 100vh;
    user-select: none;
  }}
  #hud-top {{
    position: fixed; top: 14px; left: 14px; right: 14px;
    display: flex; justify-content: space-between; align-items: flex-start; gap: 12px;
    pointer-events: none; z-index: 10; flex-wrap: wrap;
  }}
  .glass {{
    background: rgba(6, 24, 38, 0.42);
    border: 1px solid rgba(0, 229, 255, 0.28);
    border-radius: 14px;
    padding: 12px 16px;
    backdrop-filter: blur(18px) saturate(140%);
    -webkit-backdrop-filter: blur(18px) saturate(140%);
    pointer-events: auto;
    box-shadow: 0 8px 32px rgba(0, 0, 0, 0.45), inset 0 0 18px rgba(0, 229, 255, 0.06);
  }}
  h1 {{ font-size: 15px; letter-spacing: 2px; color: #7ff4ff; text-transform: uppercase; font-weight: 600; }}
  .sub {{ font-size: 12px; color: #8ec9db; margin-top: 4px; }}
  .filters {{ display: flex; gap: 7px; flex-wrap: wrap; align-items: center; }}
  button.flt {{
    background: rgba(0, 229, 255, 0.07);
    color: #b7f3ff;
    border: 1px solid rgba(0, 229, 255, 0.25);
    border-radius: 8px;
    padding: 6px 10px;
    font-size: 12px;
    cursor: pointer;
    transition: all 0.15s ease;
  }}
  button.flt:hover {{ background: rgba(0, 229, 255, 0.18); }}
  button.flt.active {{
    background: rgba(0, 229, 255, 0.26);
    color: #ffffff;
    border-color: #00e5ff;
    box-shadow: 0 0 12px rgba(0, 229, 255, 0.35);
  }}
  #legend {{
    position: fixed; left: 14px; bottom: 14px; z-index: 10;
    font-size: 12px; max-width: 280px;
  }}
  .leg-title {{ font-size: 11px; letter-spacing: 1.5px; color: #7ff4ff; text-transform: uppercase; margin-bottom: 6px; }}
  .leg-row {{ display: flex; align-items: center; gap: 8px; margin: 4px 0; color: #cdeef8; }}
  .dot {{ width: 10px; height: 10px; border-radius: 50%; display: inline-block; box-shadow: 0 0 8px currentColor; }}
  #inspector {{
    position: fixed; right: 14px; bottom: 14px; width: 335px; max-height: 78vh; overflow-y: auto;
    z-index: 10; font-size: 13px; line-height: 1.5;
  }}
  #inspector h2 {{ font-size: 14px; color: #7ff4ff; margin-bottom: 6px; }}
  .kv {{ color: #9ad1e3; }}
  .kv b {{ color: #f0fbff; }}
  .badge {{
    display: inline-block; padding: 2px 7px; border-radius: 6px;
    font-size: 11px; margin: 2px 4px 2px 0;
    background: rgba(0, 229, 255, 0.12); border: 1px solid rgba(0, 229, 255, 0.3);
  }}
  .hint {{ font-size: 11px; color: #76adc0; margin-top: 6px; }}
  canvas {{ display: block; width: 100vw; height: 100vh; cursor: grab; }}
  canvas:active {{ cursor: grabbing; }}
</style>
</head>
<body>
  <div id="hud-top">
    <div class="glass">
      <h1>JARVIS // MAP 3D TRANSPARENTE</h1>
      <div class="sub" id="meta"></div>
      <div class="hint">Glisser : rotation 3D &nbsp;•&nbsp; Molette : zoom &nbsp;•&nbsp; Clic : inspecter / flux caméra</div>
    </div>
    <div class="glass filters" id="filters">
      <button class="flt active" data-role="all">Tous</button>
      <button class="flt" data-role="pc">🖥️ PC</button>
      <button class="flt" data-role="mac">💻 Mac</button>
      <button class="flt" data-role="imprimante">🖨️ Imprimantes</button>
      <button class="flt" data-role="camera">📷 Caméras</button>
      <button class="flt" data-role="iot">💡 IoT</button>
      <button class="flt active" id="btn-autorot">⟳ Auto 3D</button>
    </div>
  </div>

  <div class="glass" id="legend">
    <div class="leg-title">Types de périphériques</div>
    <div id="legend-rows"></div>
  </div>

  <div class="glass" id="inspector">
    <h2>Inspecteur 3D</h2>
    <div class="kv">Clique sur un nœud 3D pour voir son IP, sa MAC, son type, ses ports et son flux caméra.</div>
  </div>

  <canvas id="map"></canvas>

<script>
const DATA = {payload_json};
const COLORS = {{
  routeur: "#ffb300",
  jarvis: "#00e5ff",
  pc: "#4fc3f7",
  mac: "#c084fc",
  imprimante: "#69f0ae",
  camera: "#ff5252",
  iot: "#ffd740",
  autre: "#90a4ae"
}};
const LABELS = {{
  routeur: "Routeur / Passerelle",
  jarvis: "Hôte JARVIS",
  pc: "PC Windows / Linux",
  mac: "Mac / Apple",
  imprimante: "Imprimante réseau",
  camera: "Caméra IP (Live)",
  iot: "Objet connecté (IoT)",
  autre: "Autre périphérique"
}};
const ICONS = {{
  routeur: "📡", jarvis: "🤖", pc: "🖥️", mac: "💻",
  imprimante: "🖨️", camera: "📷", iot: "💡", autre: "📱"
}};
const LAYER_Y = {{
  routeur: 0, jarvis: -45, pc: -75, mac: -55,
  imprimante: 55, camera: -105, iot: 85, autre: 65
}};

document.getElementById("meta").textContent =
  `Wi-Fi : ${{DATA.wifi.ssid}}  •  Sous-réseau : ${{DATA.subnet}}  •  Appareils : ${{DATA.nodes.length}}  •  ${{DATA.timestamp}}`;

// Légende dynamique avec compteurs par type
const counts = {{}};
DATA.nodes.forEach(n => {{ counts[n.role] = (counts[n.role] || 0) + 1; }});
document.getElementById("legend-rows").innerHTML = Object.keys(LABELS).map(role => {{
  const c = counts[role] || 0;
  return `<div class="leg-row" style="opacity:${{c ? 1 : 0.45}}">
    <span class="dot" style="background:${{COLORS[role]}}; color:${{COLORS[role]}}"></span>
    <span>${{ICONS[role]}} ${{LABELS[role]}}</span>
    <span style="margin-left:auto; color:#7ff4ff; font-weight:600">${{c}}</span>
  </div>`;
}}).join("");

const canvas = document.getElementById("map");
const ctx = canvas.getContext("2d");
let W = canvas.width = window.innerWidth;
let H = canvas.height = window.innerHeight;
window.addEventListener("resize", () => {{
  W = canvas.width = window.innerWidth;
  H = canvas.height = window.innerHeight;
}});

// Placement 3D initial en couches orbitales transparentes
const others = DATA.nodes.filter(n => n.role !== "routeur");
let idx = 0;
DATA.nodes.forEach(n => {{
  if (n.role === "routeur") {{
    n.x3 = 0; n.y3 = 0; n.z3 = 0;
  }} else {{
    const angle = (idx / Math.max(1, others.length)) * Math.PI * 2;
    const radius = 190 + (idx % 3) * 65;
    n.x3 = Math.cos(angle) * radius;
    n.z3 = Math.sin(angle) * radius;
    n.y3 = (LAYER_Y[n.role] ?? 0) + ((idx % 2 === 0 ? 1 : -1) * 18);
    idx++;
  }}
}});

let yaw = 0.45, pitch = 0.34, zoom = 1.0, autoRotate = true;
let activeFilter = "all";
let selected = DATA.nodes.find(n => n.role === "camera") || DATA.nodes.find(n => n.role === "jarvis") || DATA.nodes[0] || null;
let dragStart = null, moved = false;

function isCameraNode(n) {{
  return n.role === "camera" || !!n.stream_url || (n.ports || []).some(p => p.port === 554);
}}

function showInspector(n) {{
  if (!n) return;
  const portsHtml = (n.ports || []).map(p => `<span class="badge">${{p.port}} ${{p.label}}</span>`).join("") || "<span class='kv'>Aucun port courant ouvert</span>";
  const showCam = isCameraNode(n);
  const camUrl = n.stream_url || "";
  const streamSrc = `${{DATA.cam_base}}/stream?ip=${{encodeURIComponent(n.ip)}}` + (camUrl ? `&url=${{encodeURIComponent(camUrl)}}` : "");
  const camHtml = (showCam || n.role === "jarvis") ? `
    <div style="margin-top:10px; border-top:1px solid rgba(0,229,255,0.22); padding-top:8px;">
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
        <span style="color:#ff5252; font-weight:600; font-size:12px;">● FLUX CAMÉRA TEMPS RÉEL</span>
        ${{n.role === "jarvis" && !showCam ? `<button class="flt" id="btn-webcam">Webcam Mac</button>` : `<button class="flt" id="btn-fullscreen">Agrandir</button>`}}
      </div>
      ${{showCam ? `<img id="cam-feed" src="${{streamSrc}}" style="width:100%; border-radius:8px; border:1px solid rgba(0,229,255,0.35); background:rgba(2,8,14,0.6);" />` : `<div id="cam-slot"></div>`}}
      <div style="display:flex; gap:6px; margin-top:6px;">
        <input id="cam-url-input" type="text" value="${{camUrl}}" placeholder="rtsp://user:pass@ip:554/stream1" style="flex:1; background:rgba(0,0,0,0.45); color:#eafaff; border:1px solid rgba(0,229,255,0.3); border-radius:6px; padding:5px 8px; font-size:11px;" />
        <button class="flt" id="btn-save-cam">Connecter</button>
      </div>
    </div>
  ` : "";

  document.getElementById("inspector").innerHTML = `
    <h2>${{ICONS[n.role] || "📱"}} ${{n.alias || n.hostname || n.ip}}</h2>
    <div class="kv"><b>Type :</b> ${{LABELS[n.role] || n.role}} ${{n.is_new ? "⚠️ NOUVEAU" : ""}}</div>
    <div class="kv"><b>IP :</b> ${{n.ip}}</div>
    <div class="kv"><b>MAC :</b> ${{n.mac || "N/A"}}</div>
    <div class="kv"><b>Fabricant :</b> ${{n.vendor || "Inconnu"}}</div>
    <div class="kv"><b>Latence :</b> ${{n.rtt_ms != null ? n.rtt_ms + " ms" : "N/A"}}</div>
    <div style="margin-top:8px">${{portsHtml}}</div>
    ${{camHtml}}
  `;

  const btnCam = document.getElementById("btn-webcam");
  if (btnCam) {{
    btnCam.onclick = () => {{
      const slot = document.getElementById("cam-slot");
      if (slot) slot.innerHTML = `<img id="cam-feed" src="${{DATA.cam_base}}/stream?ip=${{encodeURIComponent(n.ip)}}&url=0" style="width:100%; border-radius:8px; border:1px solid rgba(0,229,255,0.35);" />`;
    }};
  }}
  const btnFs = document.getElementById("btn-fullscreen");
  if (btnFs) {{
    btnFs.onclick = () => {{
      const img = document.getElementById("cam-feed");
      if (img && img.requestFullscreen) img.requestFullscreen();
    }};
  }}
  const btnSave = document.getElementById("btn-save-cam");
  if (btnSave) {{
    btnSave.onclick = async () => {{
      const val = (document.getElementById("cam-url-input")?.value || "").trim();
      if (!val) return;
      n.stream_url = val;
      try {{
        await fetch(`${{DATA.cam_base}}/save_camera?ip=${{encodeURIComponent(n.ip)}}&url=${{encodeURIComponent(val)}}`);
      }} catch (e) {{}}
      showInspector(n);
    }};
  }}
}}
if (selected) showInspector(selected);

document.querySelectorAll("#filters button.flt[data-role]").forEach(btn => {{
  btn.addEventListener("click", () => {{
    document.querySelectorAll("#filters button.flt[data-role]").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    activeFilter = btn.dataset.role;
  }});
}});
document.getElementById("btn-autorot").addEventListener("click", (e) => {{
  autoRotate = !autoRotate;
  e.target.classList.toggle("active", autoRotate);
}});

function visibleNodes() {{
  if (activeFilter === "all") return DATA.nodes;
  return DATA.nodes.filter(n => n.role === "routeur" || n.role === activeFilter);
}}

function project(x, y, z) {{
  const cy = Math.cos(yaw), sy = Math.sin(yaw);
  const cp = Math.cos(pitch), sp = Math.sin(pitch);
  const x1 = x * cy - z * sy;
  const z1 = x * sy + z * cy;
  const y2 = y * cp - z1 * sp;
  const z2 = y * sp + z1 * cp;
  const fov = 720 * zoom;
  const dist = 760 + z2;
  const s = dist > 60 ? fov / dist : 0.05;
  return {{ x: W / 2 + x1 * s, y: H / 2 + y2 * s, s, z: z2 }};
}}

let lastProjected = [];
canvas.addEventListener("mousedown", e => {{
  dragStart = {{ x: e.clientX, y: e.clientY, yaw, pitch }};
  moved = false;
}});
window.addEventListener("mousemove", e => {{
  if (!dragStart) return;
  const dx = e.clientX - dragStart.x, dy = e.clientY - dragStart.y;
  if (Math.hypot(dx, dy) > 4) moved = true;
  yaw = dragStart.yaw + dx * 0.006;
  pitch = Math.max(-1.2, Math.min(1.2, dragStart.pitch + dy * 0.006));
}});
window.addEventListener("mouseup", e => {{
  if (dragStart && !moved) {{
    const rect = canvas.getBoundingClientRect();
    const mx = e.clientX - rect.left, my = e.clientY - rect.top;
    const hit = lastProjected.slice().reverse().find(p => Math.hypot(p.sx - mx, p.sy - my) < 28 * p.s);
    if (hit) {{
      selected = hit.node;
      showInspector(hit.node);
    }}
  }}
  dragStart = null;
}});
canvas.addEventListener("wheel", e => {{
  e.preventDefault();
  zoom = Math.max(0.55, Math.min(2.2, zoom - e.deltaY * 0.001));
}}, {{ passive: false }});

function draw(t) {{
  if (autoRotate && !dragStart) yaw += 0.0022;
  ctx.clearRect(0, 0, W, H);

  // Grille 3D transparente au sol (y = 115)
  ctx.lineWidth = 1;
  for (let g = -320; g <= 320; g += 80) {{
    const a = project(g, 115, -320), b = project(g, 115, 320);
    ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y);
    ctx.strokeStyle = "rgba(0, 229, 255, 0.06)"; ctx.stroke();
    const c = project(-320, 115, g), d = project(320, 115, g);
    ctx.beginPath(); ctx.moveTo(c.x, c.y); ctx.lineTo(d.x, d.y);
    ctx.strokeStyle = "rgba(0, 229, 255, 0.06)"; ctx.stroke();
  }}

  // Anneaux orbitaux 3D transparents
  [190, 255, 320].forEach(r => {{
    ctx.beginPath();
    for (let i = 0; i <= 64; i++) {{
      const a = (i / 64) * Math.PI * 2;
      const p = project(Math.cos(a) * r, 0, Math.sin(a) * r);
      if (i === 0) ctx.moveTo(p.x, p.y); else ctx.lineTo(p.x, p.y);
    }}
    ctx.strokeStyle = "rgba(0, 229, 255, 0.11)";
    ctx.stroke();
  }});

  const vis = visibleNodes();
  const routerNode = DATA.nodes.find(n => n.role === "routeur") || {{ x3: 0, y3: 0, z3: 0 }};
  const rp = project(routerNode.x3 || 0, routerNode.y3 || 0, routerNode.z3 || 0);

  // Projection + tri en profondeur (du plus loin au plus près)
  lastProjected = vis.map(n => {{
    const p = project(n.x3, n.y3, n.z3);
    return {{ node: n, sx: p.x, sy: p.y, s: p.s, z: p.z }};
  }}).sort((a, b) => b.z - a.z);

  // Liens 3D + impulsions lumineuses
  const pulse = (t * 0.0005) % 1;
  lastProjected.forEach(item => {{
    const n = item.node;
    if (n.role === "routeur") return;
    const isSel = n === selected;
    ctx.beginPath();
    ctx.moveTo(rp.x, rp.y);
    ctx.lineTo(item.sx, item.sy);
    ctx.strokeStyle = isSel ? "rgba(0, 229, 255, 0.85)" : "rgba(0, 229, 255, 0.22)";
    ctx.lineWidth = isSel ? 2.2 : 1.1;
    ctx.stroke();

    // Paquet lumineux animé le long du lien
    const px = rp.x + (item.sx - rp.x) * pulse;
    const py = rp.y + (item.sy - rp.y) * pulse;
    ctx.beginPath();
    ctx.arc(px, py, 2.2 * item.s, 0, Math.PI * 2);
    ctx.fillStyle = COLORS[n.role] || "#00e5ff";
    ctx.fill();
  }});

  // Nœuds 3D transparents (effet verre holographique)
  lastProjected.forEach(item => {{
    const n = item.node;
    const col = COLORS[n.role] || COLORS.autre;
    const isSel = n === selected;
    const baseR = (n.role === "routeur" || n.role === "jarvis") ? 25 : 18;
    const rad = Math.max(8, baseR * item.s);
    const alpha = Math.max(0.35, Math.min(1.0, 0.95 - item.z / 1200));

    ctx.save();
    ctx.globalAlpha = alpha;

    // Halo externe transparent
    ctx.beginPath();
    ctx.arc(item.sx, item.sy, rad + (isSel ? 7 : 3), 0, Math.PI * 2);
    ctx.fillStyle = isSel ? "rgba(0, 229, 255, 0.22)" : "rgba(0, 229, 255, 0.06)";
    ctx.fill();

    // Sphère verre translucide
    const grad = ctx.createRadialGradient(
      item.sx - rad * 0.3, item.sy - rad * 0.3, rad * 0.1,
      item.sx, item.sy, rad
    );
    grad.addColorStop(0, "rgba(255, 255, 255, 0.28)");
    grad.addColorStop(0.55, "rgba(6, 28, 44, 0.45)");
    grad.addColorStop(1, "rgba(0, 229, 255, 0.18)");
    ctx.beginPath();
    ctx.arc(item.sx, item.sy, rad, 0, Math.PI * 2);
    ctx.fillStyle = grad;
    ctx.fill();
    ctx.lineWidth = isSel ? 2.8 : 1.6;
    ctx.strokeStyle = col;
    ctx.stroke();

    ctx.font = Math.max(10, Math.round((n.role === "routeur" ? 19 : 15) * item.s)) + "px sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillStyle = "#ffffff";
    ctx.fillText(ICONS[n.role] || "📱", item.sx, item.sy + 1);

    const label = n.alias || n.hostname || n.ip;
    ctx.font = Math.max(9, Math.round(11.5 * item.s)) + "px sans-serif";
    ctx.fillStyle = "#e8fbff";
    ctx.fillText(label, item.sx, item.sy + rad + 13 * item.s);

    ctx.font = Math.max(8, Math.round(10 * item.s)) + "px monospace";
    ctx.fillStyle = col;
    ctx.fillText(`${{n.role.toUpperCase()}} • ${{n.ip}}`, item.sx, item.sy + rad + 26 * item.s);

    if (isCameraNode(n)) {{
      ctx.font = "bold " + Math.max(8, Math.round(10 * item.s)) + "px sans-serif";
      ctx.fillStyle = "#ff5252";
      ctx.fillText("● LIVE", item.sx, item.sy - rad - 9 * item.s);
    }}
    ctx.restore();
  }});

  requestAnimationFrame(draw);
}}
requestAnimationFrame(draw);
</script>
</body>
</html>
"""

    out_dir = Path(__file__).resolve().parent.parent / "outputs"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / "network_map.html"
    out_file.write_text(html, encoding="utf-8")

    if open_browser:
        try:
            webbrowser.open(f"http://127.0.0.1:{cam_port}/map")
        except Exception:
            try:
                webbrowser.open(out_file.as_uri())
            except Exception:
                pass

    return str(out_file), scan, wifi
