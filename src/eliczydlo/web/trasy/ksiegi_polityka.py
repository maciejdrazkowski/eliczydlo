"""Polityka rachunkowości spółki na stronie — odpowiednik `gui/screens/ksiegi_polityka.py`.

Odczyt: `polecenia.pobierz_polityke_rachunkowosci` (ta sama funkcja co CLI
`ksiegi polityka pokaz`). Zapis: `polecenia.ustal_polityke_rachunkowosci` (ta sama
co `ksiegi polityka ustal`) jako operacja z jednorazowym tokenem. Wszystkie wybory
startują puste, a formularz wymusza ich wybór (`required`). Brak wyboru albo odmowę
usługi pokazuje komunikat strony. Tor ksiąg handlowych (KPiR: 404).
"""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.web import operacje
from eliczydlo.web.akcje import uruchom, uzupelnij
from eliczydlo.web.ekrany import Ekran, Kolumna, KontekstEkranu, otworz, strona_ekranu

router = APIRouter()
EKRAN = Ekran(klucz="ksiegi_polityka", sciezka="/ksiegi/polityka")

KOLUMNY = (
    Kolumna("od", "Obowiązuje od"),
    Kolumna("do", "Obowiązuje do"),
    Kolumna("uchwala", "Uchwała"),
    Kolumna("zalacznik", "Załącznik"),
    Kolumna("rzis", "RZiS"),
    Kolumna("prog", "Próg RMK"),
)


@router.get(EKRAN.sciezka)
def polityka(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        dane = polecenia.pobierz_polityke_rachunkowosci(
            kon.cfg, kon.conn, kontekst=kon.kontekst("polityka rachunkowości")
        )
        wiersze = [
            {
                "od": w.obowiazuje_od,
                "do": w.obowiazuje_do,
                "uchwala": w.uchwala,
                "zalacznik": w.zalacznik,
                "rzis": w.wariant_rzis,
                "prog": w.prog_rmk,
            }
            for w in dane.wiersze
        ]
    return strona_ekranu(
        request,
        kon,
        "ksiegi/polityka.html",
        {
            "kolumny": KOLUMNY,
            "wiersze": wiersze,
            "wersje": dane.wiersze,
            "komunikat_biezaca": dane.komunikat_biezaca,
            "wybory": polecenia.WYBORY_POLITYKI,
            "token_ustal": operacje.nowy_token(),
        },
    )


@router.post(f"{EKRAN.sciezka}/ustal")
def ustal_polityke(
    request: Request,
    token_operacji: str = Form(""),
    obowiazuje_od: str = Form(""),
    uchwala_data: str = Form(""),
    uchwala: str = Form(""),
    zalacznik_sprawozdania: str = Form(""),
    wariant_rzis: str = Form(""),
    odroczony_podatek: str = Form(""),
    amortyzacja_bilansowa: str = Form(""),
    prog_istotnosci: str = Form(""),
    leasing: str = Form(""),
    rachunek_przeplywow: str = Form(""),
    konto_emerytalne: str = Form(""),
    metoda_wyceny: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        uzupelnij(
            {
                "obowiązuje od": obowiazuje_od,
                "data uchwały": uchwala_data,
                "uchwała": uchwala,
                "załącznik sprawozdania": zalacznik_sprawozdania,
                "wariant RZiS": wariant_rzis,
                "odroczony podatek": odroczony_podatek,
                "amortyzacja bilansowa": amortyzacja_bilansowa,
                "próg istotności RMK": prog_istotnosci,
                "leasing": leasing,
                "rachunek przepływów": rachunek_przeplywow,
            }
        )
        wynik = polecenia.ustal_polityke_rachunkowosci(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: ustalenie polityki rachunkowości od {obowiazuje_od.strip()}"),
            obowiazuje_od_tekst=obowiazuje_od,
            uchwala_data_tekst=uchwala_data,
            uchwala_oznaczenie=uchwala,
            zalacznik_sprawozdania=zalacznik_sprawozdania,
            wariant_rzis=wariant_rzis,
            odroczony_podatek=odroczony_podatek,
            amortyzacja_bilansowa=amortyzacja_bilansowa,
            prog_istotnosci_tekst=prog_istotnosci,
            leasing=leasing,
            rachunek_przeplywow=rachunek_przeplywow,
            konto_emerytalne=konto_emerytalne,
            metoda_wyceny=metoda_wyceny,
        )
        return [
            f"Zapisano politykę rachunkowości nr {wynik}. Poprzednia, jeśli była, "
            "została domknięta dniem poprzedzającym albo zastąpiona (okres niezamknięty)."
        ]

    return uruchom(
        request,
        EKRAN,
        operacja="ksiegi_polityka_ustal",
        tytul="Ustalenie polityki rachunkowości",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
        ustawia_stan=True,
    )
