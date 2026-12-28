"""Ekran „Rozliczenie miesiąca — Wyliczenia” (krok 4 z 7) na stronie.

Tylko odczyt, jak `gui/screens/wyliczenia_miesiaca.py`: stan rozliczenia
(`pobierz_stan_rozliczenia_miesiaca`) rozstrzyga, czy wyliczenia wolno
pokazać (miesiąc poza zakresem księgi i krok 4 „Zablokowane” nie wołają
`pobierz_wyliczenia_miesiaca`), a kwoty to gotowe napisy usługi. Źródła
wyliczenia to wpisy księgi z tego miesiąca (`pobierz_wiersze_ksiegi`).
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.web import formaty
from eliczydlo.web.ekrany import Ekran, Kolumna, otworz, strona_ekranu
from eliczydlo.web.okres_miesiaca import (
    Odsylacze,
    kroki_jako_wiersze,
    nazwa_miesiaca,
    odczyt_lub_odmowa,
    okres_ekranu,
)

router = APIRouter()
EKRAN = Ekran(klucz="wyliczenia_miesiaca", sciezka="/wyliczenia")

KOLUMNY_ZRODEL = (
    Kolumna("lp", "Lp"),
    Kolumna("data", "Data"),
    Kolumna("dowod", "Dowód"),
    Kolumna("opis", "Opis"),
    Kolumna("przychod", "Przychód", liczba=True),
    Kolumna("zakup", "Zakup towarów", liczba=True),
    Kolumna("uboczne", "Koszty uboczne", liczba=True),
    Kolumna("wydatek", "Wydatek", liczba=True),
)

_KROK = 4


@router.get(EKRAN.sciezka)
def wyliczenia(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        okres = okres_ekranu(request, kon.teraz)
        kontekst_polecenia = kon.kontekst("wyliczenia miesiąca")
        stan, odmowa = odczyt_lub_odmowa(
            lambda: polecenia.pobierz_stan_rozliczenia_miesiaca(
                kon.cfg, kon.conn, okres, kontekst=kontekst_polecenia
            )
        )
        kontekst: dict[str, object] = {
            "okres": okres,
            "okres_nazwa": nazwa_miesiaca(okres),
            "odmowa": odmowa,
            "kroki": [],
            "baner": "",
            "pozycje": [],
            "nie_dotyczy": [],
            "razem": "",
            "wersja_regul": "",
            "zrodla": [],
            "zrodla_kpir": True,
            "powod_braku_zrodel": "",
            "kolumny": KOLUMNY_ZRODEL,
            "pokaz": False,
        }
        if stan is not None:
            krok = stan.kroki[_KROK - 1]
            kontekst["kroki"] = kroki_jako_wiersze(stan, Odsylacze(request, kon.cfg, okres, EKRAN.klucz))
            if stan.poza_zakresem_ksiegi:
                kontekst["baner"] = (
                    "Miesiąc poza zakresem prowadzonej księgi — rozliczenie zaczyna się "
                    f"od {kon.cfg.data_rozpoczecia.isoformat()}."
                )
            elif krok.status == "Zablokowane":
                kontekst["baner"] = krok.powod_blokady
            else:
                dane, odmowa_wyliczen = odczyt_lub_odmowa(
                    lambda: polecenia.pobierz_wyliczenia_miesiaca(
                        kon.cfg, kon.conn, okres, kontekst=kontekst_polecenia
                    )
                )
                if dane is None:
                    kontekst["odmowa"] = odmowa_wyliczen
                else:
                    wiersze_ksiegi = polecenia.pobierz_zrodla_wyliczen(
                        kon.cfg, kon.conn, int(okres[:4]), kontekst=kontekst_polecenia
                    )
                    kontekst.update(
                        pokaz=True,
                        baner=krok.powod_blokady
                        if krok.status == "Oczekuje"
                        else f"Wyliczenia zakończone dla {dane.okres} — kwoty policzone na żywo, nic nie zostało zapisane.",
                        pozycje=[
                            {
                                "nazwa": p.nazwa,
                                "kwota": formaty.kwota_lub_tekst(p.kwota, p.kwota_tekst),
                                "podstawa": formaty.kwota_lub_tekst(p.podstawa, p.podstawa_tekst),
                                "odliczenia": formaty.kwota_lub_tekst(p.odliczenia, p.odliczenia_tekst),
                                "zastrzezenie": p.zastrzezenie,
                            }
                            for p in dane.pozycje
                        ],
                        nie_dotyczy=list(dane.nie_dotyczy),
                        zrodla_kpir=dane.zrodla_kpir,
                        powod_braku_zrodel=dane.powod_braku_zrodel,
                        razem=formaty.kwota_lub_tekst(dane.razem, dane.razem_tekst),
                        wersja_regul=dane.wersja_regul,
                        zrodla=[
                            {
                                "lp": formaty.tekst(w.lp),
                                "data": formaty.tekst(w.data_zdarzenia),
                                "dowod": formaty.tekst(w.kol4_nr_dowodu),
                                "opis": formaty.tekst(w.kol8_opis),
                                "przychod": formaty.kwota(w.kol11_razem_przychod),
                                "zakup": formaty.kwota(w.kol12_zakup_towarow),
                                "uboczne": formaty.kwota(w.kol13_koszty_uboczne_zakupu),
                                "wydatek": formaty.kwota(w.kol16_razem_wydatki),
                            }
                            for w in wiersze_ksiegi
                            if w.miesiac == okres
                        ],
                    )
    return strona_ekranu(request, kon, "wyliczenia_miesiaca/wyliczenia.html", kontekst)
