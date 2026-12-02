"""Ustawienia — odpowiednik `gui/screens/ustawienia.py` oraz pozycji menu
pod awatarem „Ustawienia” i „O programie…” i paska środowiska KSeF.

Środowisko KSeF (`test`/`prod`) jest wyborem SESJI i podmiotu
(`web/srodowisko_ksef.py`; start od `[ksef] srodowisko_domyslne` z
configu). Zmiana wymaga pisemnego potwierdzenia (obie strony: powrót na
`test` jest tak samo groźny jak wejście na `prod` — właściciel mógłby
wystawić fakturę przekonany, że poszła do urzędu). Najpierw ślad w
dzienniku zdarzeń (`polecenia.zmien_srodowisko_ksef`), potem zapis wyboru w
sesji. Stare środowisko liczy serwer (z sesji), nie formularz. Strona nie
zapisuje żadnego pliku konfiguracji. Rok podatkowy wybiera się na każdym
ekranie osobno (`?rok=`), więc nie ma tu globalnego selektora roku.
"""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo import __version__
from eliczydlo.klienci import polecenia
from eliczydlo.web import operacje
from eliczydlo.web.akcje import potwierdz, uruchom
from eliczydlo.web.ekrany import Ekran, KontekstEkranu, otworz, strona_ekranu
from eliczydlo.web.srodowisko_ksef import SRODOWISKA, srodowisko_ksef, ustaw_srodowisko_ksef

router = APIRouter()
EKRAN = Ekran(
    klucz="ustawienia",
    sciezka="/ustawienia",
    pokrywa=("menu_ustawienia", "menu_o_programie", "pasek_srodowiska"),
)


def fraza_zmiany(nowe: str) -> str:
    """Fraza pisemnego potwierdzenia budowana z danych, nie z formularza."""
    return f"ZMIEN NA {nowe.upper()}"


@router.get(EKRAN.sciezka)
def ustawienia(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        biezace = srodowisko_ksef(kon.sesja, kon.cfg)
        dane = polecenia.pobierz_dane_firmy(kon.cfg, kon.conn, kontekst=kon.kontekst("ustawienia"))
        docelowe = "prod" if biezace == "test" else "test"
        skutek = polecenia.ostrzezenie_zmiany_srodowiska_ksef(biezace, docelowe) or ""
        o_programie = [
            ("Wersja", __version__),
            ("Podmiot", f"{dane.nazwa} — NIP {kon.cfg.firma_nip}"),
            ("Środowisko KSeF", biezace),
            ("Konta użytkowników", "logowanie hasłem i drugim składnikiem; konta w osobnej bazie strony"),
        ]
    return strona_ekranu(
        request,
        kon,
        "ustawienia/ustawienia.html",
        {
            "biezace": biezace,
            "docelowe": docelowe,
            "skutek": skutek,
            "fraza": fraza_zmiany(docelowe),
            "o_programie": o_programie,
            "token_srodowiska": operacje.nowy_token(),
        },
    )


@router.post(f"{EKRAN.sciezka}/srodowisko-ksef")
def zmien_srodowisko(
    request: Request,
    token_operacji: str = Form(""),
    nowe: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str | list[str]:
        if nowe not in SRODOWISKA:
            raise ValueError(f"Środowisko KSeF: dozwolone {', '.join(SRODOWISKA)}.")
        stare = srodowisko_ksef(kon.sesja, kon.cfg)
        if nowe == stare:
            return f"Środowisko KSeF już jest ustawione na {stare.upper()} — nic się nie zmieniło."
        potwierdz(potwierdzenie, fraza_zmiany(nowe))
        skutek = polecenia.ostrzezenie_zmiany_srodowiska_ksef(stare, nowe) or ""
        polecenia.zmien_srodowisko_ksef(
            kon.cfg, kon.conn, stare, nowe, kontekst=kon.kontekst(f"strona: zmiana środowiska KSeF {stare} -> {nowe}")
        )
        ustaw_srodowisko_ksef(kon.ust, kon.sesja, kon.cfg, nowe)
        return [f"Środowisko KSeF tej sesji: {stare.upper()} → {nowe.upper()}.", skutek]

    return uruchom(
        request,
        EKRAN,
        operacja="ksef_srodowisko_zmien",
        tytul="Środowisko KSeF",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )
