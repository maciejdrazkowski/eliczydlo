"""Ekran „Import historii" na stronie: rejestr `faktura_import`, podgląd
partii plików FA(3) i zatwierdzenie.

Trzy klienty tej samej drogi usługowej (`uslugi.import_historii`): CLI
`import-historii`, ten ekran i okno. Podgląd NICZEGO nie zapisuje; zatwierdzenie
jest osobnym POST-em z tymi samymi plikami i wpisanym napisem potwierdzenia
(`ekrany.sprawdz_potwierdzenie`), bo strona nie ma stanu między żądaniami.
Plik, który użytkownik widział w podglądzie, ma być plikiem, który program czyta
przy zatwierdzeniu: formularz zatwierdzenia niesie tylko skróty SHA-256 plików
z podglądu (nie ich treść), a zatwierdzenie odmawia, gdy skróty się nie zgadzają.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, Request, Response, UploadFile

from eliczydlo.klienci import polecenia
from eliczydlo.uslugi.import_historii import FRAZA_POTWIERDZENIA
from eliczydlo.web import ekrany, formaty, operacje
from eliczydlo.web.adres_okresu import dopisz_okres
from eliczydlo.web.ekrany import otworz
from eliczydlo.web.wgrywanie import wczytaj_plik

router = APIRouter()
EKRAN = ekrany.Ekran(
    klucz="import_historii",
    sciezka="/import-historii",
    limity_wgrywania={
        "/import-historii/podglad": ekrany.LIMIT_PODGLAD_JPK,
        "/import-historii/zatwierdz": ekrany.LIMIT_PODGLAD_JPK,
    },
)

ROZSZERZENIA_FA3 = (".xml",)


async def _wczytaj_pliki(pliki: list[UploadFile]) -> list[tuple[str, bytes]]:
    wynik: list[tuple[str, bytes]] = []
    for plik in pliki:
        wynik.append(
            await wczytaj_plik(
                plik, limit=ekrany.LIMIT_PODGLAD_JPK, rozszerzenia=ROZSZERZENIA_FA3
            )
        )
    return wynik


def _kolumny_podgladu() -> list[Any]:
    return [
        ekrany.Kolumna("plik", "Plik"),
        ekrany.Kolumna("stan", "Stan"),
        ekrany.Kolumna("numer", "Numer"),
        ekrany.Kolumna("data", "Wystawiono"),
        ekrany.Kolumna("nabywca", "Nabywca"),
        ekrany.Kolumna("netto", "Netto", liczba=True),
        ekrany.Kolumna("vat", "VAT", liczba=True),
        ekrany.Kolumna("brutto", "Brutto", liczba=True),
        ekrany.Kolumna("waluta", "Waluta"),
        ekrany.Kolumna("szczegol", "Szczegół"),
    ]


_STANY_STRONY = {"nowa": "nowa", "duplikat": "duplikat", "odmowa": "ODMOWA"}


def _wiersz_podgladu(w: Any) -> dict[str, str]:
    if w.stan == "odmowa":
        return {"plik": w.nazwa_pliku, "stan": _STANY_STRONY[w.stan], "szczegol": w.powod or ""}
    nip = w.nabywca_nip or "(bez NIP)"
    szczegol = w.powod or f"pozycji: {w.liczba_pozycji}"
    return {
        "plik": w.nazwa_pliku,
        "stan": _STANY_STRONY[w.stan],
        "numer": w.numer,
        "data": w.data_wystawienia.isoformat() if w.data_wystawienia else "",
        "nabywca": f"{w.nabywca_nazwa} ({nip})",
        "netto": formaty.kwota(w.netto),
        "vat": formaty.kwota(w.vat),
        "brutto": formaty.kwota(w.brutto),
        "waluta": w.waluta,
        "szczegol": szczegol,
    }


def _wiersz_rejestru(w: Any) -> dict[str, str]:
    nip = w.nabywca_nip or "(bez NIP)"
    return {
        "numer": w.numer,
        "rok": str(w.rok),
        "data": w.data_wystawienia.isoformat(),
        "nabywca": f"{w.nabywca_nazwa} ({nip})",
        "netto": formaty.kwota(w.netto),
        "vat": formaty.kwota(w.vat),
        "brutto": formaty.kwota(w.brutto),
        "waluta": w.waluta,
    }


_KOLUMNY_REJESTRU = [
    ekrany.Kolumna("numer", "Numer"),
    ekrany.Kolumna("rok", "Rok"),
    ekrany.Kolumna("data", "Wystawiono"),
    ekrany.Kolumna("nabywca", "Nabywca"),
    ekrany.Kolumna("netto", "Netto", liczba=True),
    ekrany.Kolumna("vat", "VAT", liczba=True),
    ekrany.Kolumna("brutto", "Brutto", liczba=True),
    ekrany.Kolumna("waluta", "Waluta"),
]


def _strona(
    request: Request,
    kon: Any,
    *,
    podglad: Any = None,
    blad_podgladu: str | None = None,
    wynik_zatwierdzenia: dict[str, Any] | None = None,
    status: int = 200,
) -> Response:
    # Bez `?rok=` rejestr pokazuje WSZYSTKIE lata — tak jak CLI
    # `import-historii lista` bez `--rok` i odświeżenie w oknie; `?rok=RRRR`
    # zawęża. Importowana historia bywa starsza niż cztery lata wstecz, więc
    # zakładki łączą lata z wyboru roku z latami faktycznie obecnymi w rejestrze.
    surowy_rok = (request.query_params.get("rok") or "").strip()
    rok: int | None = None if not surowy_rok else ekrany.rok_z_napisu(surowy_rok, ekrany.rok_domyslny_ekranu(request, kon))
    rejestr = polecenia.pobierz_import_historii(
        kon.cfg, kon.conn, rok, kontekst=kon.kontekst("strona: rejestr importu historii")
    )
    lata = sorted(
        {int(r) for r in ekrany.lata_do_wyboru(kon.rok_biezacy, rok or kon.rok_biezacy)}
        | {w.rok for w in rejestr},
        reverse=True,
    )
    zakladki_lat = [
        {"etykieta": "wszystkie", "adres": dopisz_okres(EKRAN.sciezka, kon.okres), "aktywna": rok is None}
    ] + [
        {"etykieta": str(r), "adres": dopisz_okres(f"{EKRAN.sciezka}?rok={r}", kon.okres), "aktywna": rok == r}
        for r in lata
    ]
    kontekst: dict[str, Any] = {
        "rok_napis": "wszystkie lata" if rok is None else str(rok),
        "zakladki_lat": zakladki_lat,
        "kolumny_rejestru": _KOLUMNY_REJESTRU,
        "wiersze_rejestru": [_wiersz_rejestru(w) for w in rejestr],
        "liczba_rejestru": str(len(rejestr)),
        "fraza": FRAZA_POTWIERDZENIA,
        "token_podglad": operacje.nowy_token(),
        "token_zatwierdz": operacje.nowy_token(),
        "limit_mib": str(ekrany.LIMIT_PODGLAD_JPK // (1024 * 1024)),
        "skroty_podgladu": [] if podglad is None else list(podglad.skroty_sha256),
    }
    if podglad is not None:
        kontekst["podglad"] = {
            "kolumny": _kolumny_podgladu(),
            "wiersze": [_wiersz_podgladu(w) for w in podglad.wiersze],
            "nowe": str(podglad.liczba_nowych),
            "duplikaty": str(podglad.liczba_duplikatow),
            "odmowy": podglad.liczba_odmow,
        }
    if blad_podgladu is not None:
        kontekst["blad_podgladu"] = blad_podgladu
    if wynik_zatwierdzenia is not None:
        kontekst["wynik_zatwierdzenia"] = wynik_zatwierdzenia
    return ekrany.strona_ekranu(
        request, kon, "import_historii/import_historii.html", kontekst, status=status
    )


@router.get(EKRAN.sciezka)
def import_historii(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        return _strona(request, kon)


@router.post("/import-historii/podglad")
async def podglad(request: Request, pliki: list[UploadFile] = File(...)) -> Response:
    """Podgląd partii FA(3): czytanie plików i bazy, bez zapisu (ten sam
    adapter odczytu co CLI bez `--zatwierdz`). Odmowa parsera wraca jako
    treść strony, nie 500: plik bywa obcego pochodzenia."""
    wczytane = await _wczytaj_pliki(pliki)
    with otworz(request, EKRAN) as kon:
        try:
            wynik = polecenia.podglad_importu_faktur(
                kon.cfg, kon.conn, wczytane, kontekst=kon.kontekst("strona: podgląd importu FA(3)")
            )
        except formaty.ODMOWY_DOMENOWE as blad:  # odmowa domeny to wynik podglądu
            return _strona(request, kon, blad_podgladu=formaty.opis_odmowy(blad), status=400)
        return _strona(request, kon, podglad=wynik)


@router.post("/import-historii/zatwierdz")
async def zatwierdz(
    request: Request,
    pliki: list[UploadFile] = File(...),
    potwierdzenie: str = Form(""),
    token_operacji: str = Form(""),
    sha256: list[str] = Form([]),
) -> Response:
    """Zatwierdzenie: te same pliki co w podglądzie (ich skróty SHA-256 z formularza
    podglądu), napis potwierdzenia, wstawienie do rejestru (adapter mutujący, jak CLI
    `--zatwierdz`)."""
    ekrany.sprawdz_potwierdzenie(potwierdzenie, FRAZA_POTWIERDZENIA)
    operacje.sprawdz_token(token_operacji)
    wczytane = await _wczytaj_pliki(pliki)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            wynik = polecenia.zatwierdz_import_faktur(
                kon.cfg,
                kon.conn,
                wczytane,
                kontekst=kon.kontekst("strona: zatwierdzenie importu historii FA(3)"),
                oczekiwane_sha256=tuple(sha256),
            )
            tekst = f"Zaimportowano faktur: {len(wynik.importowane)}."
            if wynik.pominiete_duplikaty:
                tekst += f" Pominięte duplikaty: {', '.join(wynik.pominiete_duplikaty)}."
            return {"tekst": tekst}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "import_historii_zatwierdz",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        wynik_widok = {
            "tekst": str(wynik.get("tekst", wynik.get("blad", ""))),
            "blad": "blad" in wynik,
            "powtorka": stan == "powtorka",
        }
        return _strona(request, kon, wynik_zatwierdzenia=wynik_widok, status=409 if stan == "w_toku" else 200)
