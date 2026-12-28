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
from eliczydlo.bledy import KolejkaError, KsefError
from eliczydlo.klienci import polecenia
from eliczydlo.ksef import certyfikaty as ksef_certyfikaty
from eliczydlo.uslugi import kolejka
from eliczydlo.web import operacje
from eliczydlo.web.akcje import potwierdz, uruchom
from eliczydlo.web.ekrany import Ekran, KontekstEkranu, otworz, sprawdz_potwierdzenie, strona_ekranu
from eliczydlo.web.operacje import sprawdz_token
from eliczydlo.web.srodowisko_ksef import SRODOWISKA, srodowisko_ksef, ustaw_srodowisko_ksef
from eliczydlo.web.trasy.zadania import fragment_zadania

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
            "token_aktualizacji": operacje.nowy_token(),
            "token_kopii": operacje.nowy_token(),
            "token_wniosku": operacje.nowy_token(),
            "fraza_wniosku": FRAZA_WNIOSKU,
            "typy_certyfikatu": [(typ, ksef_certyfikaty.ETYKIETY_TYPU[typ]) for typ in ksef_certyfikaty.TYPY],
        },
    )


@router.post(f"{EKRAN.sciezka}/aktualizacja-sprawdz")
def sprawdz_aktualizacje(
    request: Request,
    token_operacji: str = Form(""),
) -> Response:
    """Sprawdzenie GitHub Releases NA POLECENIE użytkownika strony.

    Sieć na stronie idzie WYŁĄCZNIE przez kolejkę workera (ten sam
    kontrakt co sprawdzenie białej listy): trasa tylko ZLECĄ zadanie
    `aktualizacja_sprawdz` i zwraca fragment stanu, który odpytuje sam
    siebie co 2 s. Stan zadania odpytuje `GET /zadania/{token}`; dowodem
    sprawdzenia jest wpis `aktualizacja_sprawdz` w `dziennik_zdarzen`,
    nie komunikat na stronie."""
    token = sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "aktualizacja_sprawdz",
                {},
                kontekst=kon.kontekst("strona: sprawdzenie nowej wersji programu"),
            )
        except KolejkaError as blad:
            return fragment_zadania(request, None, blad=str(blad), status=400)
    return fragment_zadania(request, zadanie)


@router.post(f"{EKRAN.sciezka}/aktualizacja-kopia")
def kopia_przed_aktualizacja(
    request: Request,
    token_operacji: str = Form(""),
    wersja: str = Form(""),
) -> Response:
    """Kopia bazy PRZED instalacją nowej wersji — operacja LOKALNA w
    procesie strony (ten sam kontrakt co kopia na ekranie Backup):
    bez sieci, z jednorazowym tokenem, ta sama funkcja co
    `aktualizacja kopia` w konsoli i przycisk w oknie (reguła 4).
    Numer wersji docelowej pochodzi od użytkownika z wyniku sprawdzenia;
    odmowa przy pustym numerze jest wynikiem formularza, zanim ruszy
    krok nieodwracalny (VACUUM INTO)."""

    def wykonaj(kon: KontekstEkranu) -> list[str]:
        zrzut = polecenia.zrob_kopie_przed_aktualizacja(
            kon.cfg, kon.conn, wersja, kontekst=kon.kontekst("strona: kopia przed aktualizacją")
        )
        return [
            f"Kopia przed aktualizacją do {wersja.strip()}: {zrzut.nazwa_pliku} (SHA-256 {zrzut.sha256}).",
            # Strona działa z serwera, więc mowa o wdrożeniu na serwerze, a nie o instalatorze okna.
            "Najpierw wdróż tę wersję na serwerze, a nowe okno zainstaluj obok starego (docs/INSTALACJA-SERWERA.md).",
        ]

    return uruchom(
        request,
        EKRAN,
        operacja="aktualizacja_kopia",
        tytul="Kopia przed aktualizacją",
        token=token_operacji,
        wykonaj=wykonaj,
        odmowa_zwalnia_token=True,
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
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


#: Pisemne potwierdzenie zlecenia wniosku: wniosek tworzy zasób po stronie
#: KSeF i liczy się do limitu wniosków podmiotu, więc wymaga jawnego
#: zdania jak inne operacje nieodwracalne. Środowisko i typ wybiera
#: formularz, fraza jest stała.
FRAZA_WNIOSKU = "ZLOZ WNIOSEK"

ODMOWA_SRODOWISKA_WNIOSKU = (
    "Wniosek o certyfikat KSeF wolno złożyć tylko na test albo demo; "
    "produkcja wymaga osobnej decyzji o pierwszej autoryzacji."
)


@router.post(f"{EKRAN.sciezka}/certyfikat-wniosek")
def wniosek_certyfikat(
    request: Request,
    token_operacji: str = Form(""),
    srodowisko: str = Form(""),
    typ: str = Form(""),
    nazwa: str = Form(""),
    referencja: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Zlecenie wniosku o certyfikat KSeF do kolejki workera (sieć nie
    wychodzi ze strony). Odmowy walidacji idą PRZED zleceniem: wniosek
    tworzy zasób w KSeF, więc błędne dane nie mogą dotknąć nawet kolejki.
    Z numerem referencyjnym to dokończenie przerwanego wniosku: zlecenie niesie
    numer zamiast nazwy, bo kolejka odrzuca pusty napis w `nazwa`."""
    token = operacje.sprawdz_token(token_operacji)
    if srodowisko not in ksef_certyfikaty.SRODOWISKA_WNIOSKU:
        return fragment_zadania(request, None, blad=ODMOWA_SRODOWISKA_WNIOSKU, status=400)
    if typ not in ksef_certyfikaty.TYPY:
        return fragment_zadania(
            request,
            None,
            blad=f"Nieznany typ certyfikatu: dozwolone {', '.join(ksef_certyfikaty.TYPY)}.",
            status=400,
        )
    referencja = referencja.strip()
    if referencja:
        parametry: dict[str, str] = {"srodowisko": srodowisko, "typ": typ, "referencja": referencja}
    else:
        try:
            ksef_certyfikaty.sprawdz_nazwe_wlasna(nazwa)
        except KsefError as blad:
            return fragment_zadania(request, None, blad=str(blad), status=400)
        parametry = {"srodowisko": srodowisko, "typ": typ, "nazwa": nazwa}
    sprawdz_potwierdzenie(potwierdzenie, FRAZA_WNIOSKU)
    with otworz(request, EKRAN) as kon:
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "ksef_wniosek_certyfikat",
                parametry,
                kontekst=kon.kontekst(f"strona: wniosek o certyfikat KSeF ({typ}, {srodowisko})"),
            )
        except KolejkaError as blad:
            if blad.kod == "kolejka.konflikt_tokenu":
                return fragment_zadania(request, None, blad=str(blad), status=409)
            return fragment_zadania(request, None, blad=str(blad), status=400)
    return fragment_zadania(request, zadanie)
