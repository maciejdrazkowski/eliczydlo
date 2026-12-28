"""Centrum systemu — Podmioty — odpowiednik `gui/screens/centrum_podmioty.py`.

Pokazuje podmiot bieżącej sesji (opis bazy z `polecenia.pobierz_opis_srodowiska`)
i podmioty, na które wolno przełączyć sesję (`polecenia.pobierz_podmioty_rejestru`:
config procesu strony i rejestr `ELICZYDLO_REJESTR`).

Przełączenie zmienia WYŁĄCZNIE `entity_id` i token CSRF tej jednej sesji w bazie kont
(`magazyn.zmien_podmiot_sesji`); stare formularze, otwarte przed przełączeniem, dostają 403. Wybrany `entity_id` musi być jednym z
podmiotów z listy i dać się wczytać (`cfg_podmiotu`: config z rejestru o tym
samym NIP-ie) — nic z formularza nie trafia do ścieżki ani do configu.
Każde żądanie otwiera bazę podmiotu SESJI, więc po przełączeniu strona widzi
wyłącznie dane nowego podmiotu, a poprzedni pozostaje nietknięty. Środowisko
KSeF jest wyborem per podmiot (`web/srodowisko_ksef.py`).
"""

from __future__ import annotations

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from eliczydlo.klienci import polecenia
from eliczydlo.konta import magazyn
from eliczydlo.uslugi import nawigacja
from eliczydlo.web.auth import sesje
from eliczydlo.web.ekrany import Ekran, dostepny, otworz, strona_ekranu
from eliczydlo.web.zaleznosci import baza_kont, cfg_podmiotu

router = APIRouter()
EKRAN = Ekran(klucz="centrum_podmioty", sciezka="/centrum/podmioty")


@router.get(EKRAN.sciezka)
def podmioty(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        opis = polecenia.pobierz_opis_srodowiska(kon.cfg, kon.conn, kontekst=kon.kontekst("podmioty"))
        rejestr = polecenia.pobierz_podmioty_rejestru(kon.cfg)
        opis_bazy = [
            ("Nazwa", opis.podmiot.nazwa),
            ("NIP", opis.podmiot.entity_id),
            ("Księgi", "Księgi rachunkowe" if dostepny(nawigacja.TOR_KSIEGI_HANDLOWE, kon.cfg) else "KPiR"),
            ("Rozmiar bazy", opis.rozmiar_bazy_tekst),
            ("Szybka kontrola bazy (bez indeksów)", opis.integralnosc),
            ("Migracje", f"{opis.migracje_zastosowane} z {opis.migracje_dostepne}"),
        ]
        if opis.migracje_zalegle:
            opis_bazy.append(("Migracje zaległe", ", ".join(opis.migracje_zalegle)))
        wiersze = [
            {"entity_id": p.entity_id, "nazwa": p.nazwa or "(bez nazwy)", "biezacy": p.entity_id == kon.sesja.entity_id}
            for p in rejestr
        ]
    return strona_ekranu(request, kon, "centrum/podmioty.html", {"opis_bazy": opis_bazy, "podmioty": wiersze})


@router.post(f"{EKRAN.sciezka}/przelacz")
def przelacz(request: Request, entity_id: str = Form("")) -> Response:
    with otworz(request, EKRAN) as kon:
        znane = {p.entity_id for p in polecenia.pobierz_podmioty_rejestru(kon.cfg)}
        if entity_id not in znane:
            raise HTTPException(status_code=400, detail="Tego podmiotu nie ma na liście podmiotów strony.")
        cfg_podmiotu(kon.ust, entity_id)
        with baza_kont(kon.ust) as web:
            if not magazyn.zmien_podmiot_sesji(web, kon.sesja.skrot_tokenu, entity_id, sesje.nowy_csrf()):
                raise HTTPException(status_code=409, detail="Sesja już nie istnieje — zaloguj się ponownie.")
    return RedirectResponse(EKRAN.sciezka, status_code=303)
