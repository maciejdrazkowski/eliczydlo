"""Czcionka IBM Plex Sans jest dostępna bez sesji.

Strona logowania też wczytuje ten krój, więc zasób nie może wymagać sesji
ani mieć nagłówka `Cache-Control: no-store`, którego używa reszta odpowiedzi
dynamicznych.
"""

from __future__ import annotations


def test_czcionka_regular_bez_logowania(klient):
    odp = klient.get("/czcionki/IBMPlexSans-Regular.ttf")
    assert odp.status_code == 200
    assert odp.content
    assert odp.headers.get("cache-control") != "no-store"
