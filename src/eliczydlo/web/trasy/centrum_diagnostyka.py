"""Centrum systemu → Diagnostyka (ekran `centrum_diagnostyka`): odczyt stanu i zapis zaległych plików.

Test diagnostyczny (`klienci.polecenia.pobierz_diagnostyke`, ten sam adapter
co okno) uruchamia się na żądanie — przyciskiem „Uruchom pełny test” (GET
`?uruchom=1`), tak jak w oknie: strona nie twierdzi „wszystko w porządku”,
dopóki testu nie wykonano. Każdy obszar, który się nie sprawdził, jest
pokazany jako „nie udało się sprawdzić (powód)”, nigdy jako „brak
problemów”.

Przycisk „Zapisz zaległe pliki” (POST) woła tę samą usługę co okno: plik, którego zapis nie wyszedł
na dysk, zapisuje się ponownie z bazy. Żadnych innych zapisów tu nie ma.

Eksport pakietu diagnostycznego jest w oknie wyłączony (brak redakcji
dziennika) i tu też go nie ma.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.uslugi.diagnostyka import certyfikat_waznosc_tekst
from eliczydlo.web import operacje
from eliczydlo.web.akcje import uruchom
from eliczydlo.web.ekrany import Ekran, Kolumna, KontekstEkranu, otworz, strona_ekranu

router = APIRouter()
EKRAN = Ekran(klucz="centrum_diagnostyka", sciezka="/centrum/diagnostyka", pokrywa=("menu_diagnostyka",))

ETYKIETA_STATUSU = {"ok": "Zdrowa", "uwaga": "Uwaga", "brak": "Brak"}
KOLUMNY = (
    Kolumna("obszar", "Obszar"),
    Kolumna("status", "Status"),
    Kolumna("szczegoly", "Szczegóły"),
    Kolumna("sprawdzono", "Sprawdzono"),
)
NIEURUCHOMIONY = (
    "Test diagnostyczny nie był jeszcze uruchomiony w tej sesji — naciśnij „Uruchom pełny test”. "
    "Pusta tabela wyników i pusta lista incydentów nie znaczą „wszystko w porządku”."
)


def widok_stanu(stan: Any) -> dict[str, Any]:
    """Stan systemu jako gotowe napisy — te same zdania co kafle okna."""
    sekrety = stan.sekrety
    if stan.automat_blad:
        automat = (
            f"Automat pobierania KSeF: nie udało się sprawdzić ({stan.automat_blad}). Odśwież ponownie; "
            "jeśli się powtarza, sprawdź dziennik zdarzeń ręcznie."
        )
    else:
        automat = f"Automat pobierania KSeF: {stan.automat.komunikat}"
    if stan.sekrety_blad:
        powod = (
            f"nie udało się sprawdzić ({stan.sekrety_blad}). Sprawdź materiały KSeF w katalogu sekretów "
            "ręcznie, potem odśwież ponownie."
        )
        certyfikat = f"Certyfikat KSeF: {powod}"
        haslo = f"Format zapisu hasła .p12: {powod}"
    else:
        if sekrety.certyfikat_obecny:
            certyfikat = (
                f"Certyfikat KSeF ({sekrety.certyfikat_srodowisko}): {certyfikat_waznosc_tekst(sekrety)}."
            )
        elif sekrety.niesprawdzono_w_procesie:
            certyfikat = (
                f"Certyfikat KSeF ({sekrety.certyfikat_srodowisko}): nie sprawdzono w tym procesie, "
                "bo źródłem sekretów są poświadczenia systemd, a certyfikatu nie widać w tym procesie."
            )
        else:
            certyfikat = f"Certyfikat KSeF: nie znaleziono dla środowiska {sekrety.certyfikat_srodowisko}."
        if sekrety.haslo_p12_zaszyfrowane is None:
            haslo = "Format zapisu hasła .p12: brak wpisu."
        elif sekrety.haslo_p12_zaszyfrowane:
            haslo = f"Format zapisu hasła .p12: zaszyfrowane ({sekrety.haslo_p12_format})."
        else:
            haslo = "Format zapisu hasła .p12: JAWNY TEKST — zaszyfruj hasło (CLI: sekrety zaszyfruj-haslo-p12)."
    if stan.zdarzenia_blad:
        audyt = f"Zdarzenia (24h): nie udało się sprawdzić ({stan.zdarzenia_blad})."
    elif stan.zdarzenia_24h:
        audyt = f"Zdarzenia (24h): {stan.zdarzenia_24h}."
    else:
        audyt = "Zdarzenia (24h): brak zdarzeń w ostatnich 24 godzinach."
    if stan.nieudane_operacje_blad:
        incydenty = [f"Nie udało się sprawdzić: {stan.nieudane_operacje_blad}"]
    elif stan.nieudane_operacje:
        incydenty = list(stan.nieudane_operacje)
    else:
        incydenty = ["Brak zdarzeń w dzienniku."]
    return {
        "pozycje": [
            {
                "obszar": p.obszar,
                "status": ETYKIETA_STATUSU.get(p.status, p.status),
                "szczegoly": p.szczegoly,
                "sprawdzono": p.sprawdzono_tekst,
            }
            for p in stan.pozycje
        ],
        "kafle": [automat, certyfikat, haslo, audyt],
        "incydenty": incydenty,
    }


@router.get(EKRAN.sciezka)
def diagnostyka(request: Request) -> Response:
    uruchom = request.query_params.get("uruchom") == "1"
    with otworz(request, EKRAN) as kon:
        stan = (
            polecenia.pobierz_diagnostyke(kon.cfg, kon.conn, kontekst=kon.kontekst("diagnostyka"))
            if uruchom
            else None
        )
    return strona_ekranu(
        request,
        kon,
        "diagnostyka/stan.html",
        {
            "kolumny": KOLUMNY,
            "uruchomiony": uruchom,
            "nieuruchomiony": NIEURUCHOMIONY,
            "widok": widok_stanu(stan) if stan is not None else None,
            "token_zalegle": operacje.nowy_token(),
        },
    )


@router.post(f"{EKRAN.sciezka}/zalegle-pliki")
def zapisz_zalegle_pliki(request: Request, token_operacji: str = Form("")) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        zapisane, bledy = polecenia.ponow_zalegle_pliki(
            kon.cfg, kon.conn, kontekst=kon.kontekst("strona: zaległe pliki")
        )
        linie = [f"Zapisano: {sciezka}." for sciezka in zapisane] or ["Nie ma plików czekających na zapis."]
        linie += [f"Nie udało się zapisać: {blad}" for blad in bledy]
        return linie

    # Bez zwolnienia tokenu: zapis pliku z kolejki jest zatwierdzony na dysku, a poprawionego wysłania nie ma.
    # Token odnawia się po każdej odpowiedzi bez `blad` (także z błędami zapisu w `linie`), więc drugie kliknięcie
    # z przycisku trafia w nową operację, a nie w zapamiętany wynik pierwszego.
    return uruchom(
        request,
        EKRAN,
        operacja="diagnostyka_zalegle_pliki",
        tytul="Zaległe pliki",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        skrot_danych=True,
        id_tokenu="tok-zalegle",
    )
