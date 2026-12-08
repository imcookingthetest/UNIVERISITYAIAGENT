"""Regole comuni a tutti i test.

1. RETE CHIUSA: nessun test può raggiungere un host che non sia locale. Se un test (o il codice che prova) tentasse
   di chiamare Cloudflare, Gemini o qualunque altro servizio, fallirebbe subito con un errore chiaro invece di
   consumare quota. I server finti dei test stanno su 127.0.0.1.
2. CANCELLO GEMINI isolato: ogni test usa un file di stato proprio, CHIUSO di default; non si tocca mai la cartella
   dati dell'utente.
3. Nessuna credenziale vera: le chiavi si leggono solo dalle funzioni iniettate nei test.
"""
from __future__ import annotations

import socket

import pytest

from universityagent.providers import gate

_LOCAL = {"127.0.0.1", "::1", "localhost", "0.0.0.0", ""}
_real_getaddrinfo = socket.getaddrinfo
_real_connect = socket.socket.connect


def _host(addr):
    return addr[0] if isinstance(addr, tuple) and addr else addr


@pytest.fixture(autouse=True)
def _network_closed(monkeypatch):
    def getaddrinfo(host, *a, **k):
        if host not in _LOCAL:
            raise OSError(f"test network is closed: refused to resolve {host!r}")
        return _real_getaddrinfo(host, *a, **k)

    def connect(self, addr, *a, **k):
        h = _host(addr)
        if isinstance(h, str) and h not in _LOCAL:
            raise OSError(f"test network is closed: refused to connect to {h!r}")
        return _real_connect(self, addr, *a, **k)

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(socket.socket, "connect", connect)
    yield


class MemoryKeyring:
    """Credential Manager finto, in memoria: i test non leggono né scrivono mai le credenziali vere dell'utente."""

    def __new__(cls):
        import keyring
        from keyring.backend import KeyringBackend

        class _Mem(KeyringBackend):
            priority = 1

            def __init__(self):
                super().__init__()
                self.d = {}

            def get_password(self, service, username):
                return self.d.get((service, username))

            def set_password(self, service, username, password):
                self.d[(service, username)] = password

            def delete_password(self, service, username):
                if (service, username) not in self.d:
                    raise keyring.errors.PasswordDeleteError("not found")
                del self.d[(service, username)]

        return _Mem()


@pytest.fixture(autouse=True)
def _keyring_in_memory():
    import keyring
    previous = keyring.get_keyring()
    mem = MemoryKeyring()
    keyring.set_keyring(mem)
    yield mem
    keyring.set_keyring(previous)


@pytest.fixture(autouse=True)
def _gate_isolated(tmp_path, monkeypatch):
    monkeypatch.delenv("UA_SECRET_GEMINI", raising=False)
    monkeypatch.delenv("UA_SECRET_CLOUDFLARE", raising=False)
    monkeypatch.delenv("UA_SECRET_ROUTER9", raising=False)
    monkeypatch.delenv("UA_SECRET_BLAZEAPI", raising=False)
    gate.configure(tmp_path / "gates_test.json")
    yield
    gate.configure(None)
