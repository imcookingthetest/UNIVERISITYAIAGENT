"""Salva in Gestione credenziali di Windows la chiave del router e il token Wit.ai.

Lo esegui TU nel tuo terminale: cio' che incolli non viene mostrato, ne' scritto in file o log.
La chiave Cloudflare NON va qui: si inserisce nella pagina del router.
"""
import getpass

import keyring

from uatest.core import KEYRING_SERVICE

for name, label in (("router", "Chiave unica del router (pagina Keys, inizia di solito con 'freellmapi-')"),
                    ("wit", "Token server Wit.ai (facoltativo)")):
    present = " [gia' salvata]" if keyring.get_password(KEYRING_SERVICE, name) else ""
    value = getpass.getpass(f"{label}{present}\n  incolla e premi Invio (vuoto = lascia com'e'): ").strip()
    if value:
        keyring.set_password(KEYRING_SERVICE, name, value)
        print("  salvata.")
