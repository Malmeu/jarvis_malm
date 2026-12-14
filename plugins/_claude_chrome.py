"""
Chrome invisible (headless) pour le mode Claude.

Une session par travail de Claude : ouverte au premier besoin, fermée à la fin
du travail. Playwright en API synchrone, donc tout se passe dans le thread du
travail (jamais sur le thread Qt, jamais sur la boucle asyncio de main.py).

Le profil est un dossier à part (memory/claude_chrome/), pas le profil Chrome
de l'utilisateur : un profil réel ne peut pas être ouvert deux fois pendant que
Chrome tourne déjà, et Claude n'a pas à hériter de toutes les sessions ouvertes.
Les connexions faites dans ce profil (par exemple en le lançant une fois en
mode visible) sont gardées d'une fois sur l'autre.

Google Chrome s'il est installé (channel="chrome"), sinon le Chromium fourni
avec Playwright — macOS comme Windows.
"""
from __future__ import annotations

from pathlib import Path

_BASE = Path(__file__).resolve().parent.parent
PROFILE_DIR = _BASE / "memory" / "claude_chrome"
_MAX_TEXT = 12_000


class ChromeSession:
    def __init__(self, log=print):
        self._log = log
        self._pw = None
        self._ctx = None
        self._page = None
        self.engine = ""

    # -- cycle de vie --------------------------------------------------------
    def _ensure(self):
        if self._page is not None:
            return self._page
        from playwright.sync_api import sync_playwright

        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        self._pw = sync_playwright().start()
        errors = []
        for channel in ("chrome", None):
            try:
                kw = {"headless": True, "viewport": {"width": 1366, "height": 900}}
                if channel:
                    kw["channel"] = channel
                self._ctx = self._pw.chromium.launch_persistent_context(str(PROFILE_DIR), **kw)
                self.engine = "Google Chrome" if channel else "Chromium"
                break
            except Exception as e:  # Chrome absent -> Chromium de Playwright
                errors.append(f"{channel or 'chromium'}: {e}")
        if self._ctx is None:
            self.close()
            raise RuntimeError("impossible de lancer Chrome en arrière-plan — " + " | ".join(errors)[:400])
        self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        self._page.set_default_timeout(15_000)
        self._log(f"CLAUDE: {self.engine} lancé en arrière-plan.")
        return self._page

    def close(self):
        for obj, meth in ((self._ctx, "close"), (self._pw, "stop")):
            if obj is not None:
                try:
                    getattr(obj, meth)()
                except Exception as e:
                    print(f"[claude_chrome] fermeture: {e}")
        self._pw = self._ctx = self._page = None

    # -- lecture -------------------------------------------------------------
    def _snapshot(self, note: str = "") -> str:
        page = self._page
        try:
            text = page.inner_text("body", timeout=8_000)
        except Exception:
            text = ""
        text = "\n".join(l.strip() for l in text.splitlines() if l.strip())
        cut = len(text) > _MAX_TEXT
        head = (note + "\n" if note else "") + f"URL : {page.url}\nTitre : {page.title()}\n"
        return head + "\n" + text[:_MAX_TEXT] + ("\n[… texte tronqué]" if cut else "")

    def _links(self, limit: int = 40) -> str:
        try:
            links = self._page.eval_on_selector_all(
                "a[href]",
                "els => els.map(e => [e.innerText.trim().slice(0,80), e.href])"
                ".filter(x => x[0] && x[1].startsWith('http'))")
        except Exception as e:
            return f"(liens illisibles : {e})"
        seen, out = set(), []
        for label, href in links:
            if href in seen:
                continue
            seen.add(href)
            out.append(f"- {label} → {href}")
            if len(out) >= limit:
                break
        return "\n".join(out) or "(aucun lien)"

    # -- point d'entrée unique de l'outil ------------------------------------
    def run(self, args: dict) -> str:
        action = str(args.get("action") or "").strip().lower()
        url = str(args.get("url") or "").strip()
        cible = str(args.get("cible") or "").strip()
        texte = str(args.get("texte") or "")
        page = self._ensure()

        if action == "ouvrir":
            if not url:
                return "Erreur : 'url' est obligatoire pour ouvrir."
            if not url.startswith(("http://", "https://")):
                url = "https://" + url
            page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            try:
                page.wait_for_load_state("networkidle", timeout=6_000)
            except Exception:
                pass
            return self._snapshot()
        if action == "lire":
            return self._snapshot()
        if action == "liens":
            return f"URL : {page.url}\n" + self._links()
        if action == "cliquer":
            if not cible:
                return "Erreur : 'cible' (texte visible ou sélecteur CSS) est obligatoire."
            loc = page.get_by_text(cible, exact=False).first
            try:
                loc.click(timeout=6_000)
            except Exception:
                page.locator(cible).first.click(timeout=6_000)
            try:
                page.wait_for_load_state("domcontentloaded", timeout=10_000)
            except Exception:
                pass
            return self._snapshot(f"Cliqué sur « {cible} ».")
        if action == "remplir":
            if not cible:
                return "Erreur : 'cible' (libellé, placeholder ou sélecteur CSS) est obligatoire."
            field = None
            for getter in (page.get_by_label, page.get_by_placeholder):
                try:
                    cand = getter(cible).first
                    if cand.count():
                        field = cand
                        break
                except Exception:
                    pass
            field = field or page.locator(cible).first
            field.fill(texte, timeout=6_000)
            if args.get("valider"):
                field.press("Enter")
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=10_000)
                except Exception:
                    pass
                return self._snapshot(f"Champ « {cible} » rempli et validé.")
            return f"Champ « {cible} » rempli."
        return "Erreur : action inconnue (ouvrir, lire, liens, cliquer, remplir)."


TOOL = {
    "name": "chrome",
    "description": (
        "Google Chrome invisible sur l'ordinateur de l'utilisateur. Pour les pages que "
        "web_fetch ne peut pas lire (pages dynamiques en JavaScript, sites qui demandent de "
        "cliquer ou de remplir un formulaire de recherche). Actions : ouvrir (url) · lire · "
        "liens · cliquer (cible = texte visible ou sélecteur CSS) · remplir (cible, texte, "
        "valider=true pour appuyer sur Entrée). Chaque action renvoie le texte de la page. "
        "N'envoie jamais de formulaire qui achète, publie, envoie un message ou se connecte."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["ouvrir", "lire", "liens", "cliquer", "remplir"]},
            "url": {"type": "string", "description": "Adresse à ouvrir (action ouvrir)."},
            "cible": {"type": "string", "description": "Texte visible, libellé ou sélecteur CSS."},
            "texte": {"type": "string", "description": "Texte à saisir (action remplir)."},
            "valider": {"type": "boolean", "description": "Appuyer sur Entrée après avoir rempli."},
        },
        "required": ["action"],
    },
}
