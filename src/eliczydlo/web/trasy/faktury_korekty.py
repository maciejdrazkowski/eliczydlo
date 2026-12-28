"""Ekran „Korekta faktury” (FV, ZAL i ROZ) dla KPiR i spółki.

Strona zleca korektę przez kolejkę (`faktura_korekta`), tak jak wystawienie ZAL i ROZ: wysyłka
do KSeF idzie wyłącznie przez workera, środowisko bierze z sesji. Odmowy rodzaju, typu korekty,
numeru, potwierdzenia i brakujących pól wychodzą PRZED kolejką i nie zużywają tokenu operacji.
Zły zapis pozycji, kwoty albo daty odmawia adapter w workerze (ta sama droga co CLI i okno). Adapter
to `klienci.polecenia.koryguj_fakture_z_formularza`.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response

from eliczydlo.bledy import KolejkaError
from eliczydlo.uslugi import kolejka
from eliczydlo.web import operacje
from eliczydlo.web.ekrany import Ekran, otworz, sprawdz_potwierdzenie, strona_ekranu
from eliczydlo.web.srodowisko_ksef import srodowisko_ksef
from eliczydlo.web.trasy.zadania import fragment_zadania

router = APIRouter()
EKRAN = Ekran(klucz="faktury_korekty", sciezka="/faktury-korekty", pokrywa=())

#: `TypKorekty` FA(3), które obsługuje program (tak samo jak `faktury koryguj --typ-korekty`).
_TYPY_KOREKTY = ("1", "2")
#: Wybór przy podwyżce w innym miesiącu (`--przyczyna-od-wystawienia`): "" to brak wyboru, adapter odmówi.
_PRZYCZYNY_OD_WYSTAWIENIA = {"": None, "tak": True, "nie": False}


def _fraza(srodowisko: str, numer: str) -> str:
    return f"WYSLIJ {srodowisko.upper()} {numer}"


@router.get(EKRAN.sciezka)
def strona(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        widok: dict[str, Any] = {
            "token_korekty": operacje.nowy_token(),
            "srodowisko": srodowisko_ksef(kon.sesja, kon.cfg),
        }
        return strona_ekranu(request, kon, "faktury_korekty/strona.html", widok)


@router.post("/faktury-korekty/koryguj")
def koryguj(
    request: Request,
    token_operacji: str = Form(""),
    potwierdzenie: str = Form(""),
    numer_korygowanej: str = Form(""),
    pozycje: str = Form(""),
    kwota_zaplaty: str = Form(""),
    przyczyna: str = Form(""),
    typ_korekty: str = Form(""),
    data_wystawienia: str = Form(""),
    termin: str = Form(""),
    przyczyna_od_wystawienia: str = Form(""),
    data_przyczyny: str = Form(""),
    potwierdzam_9a: str = Form(""),
) -> Response:
    """Krok zlecenia korekty workerowi. `pozycje` to wiersze `LP:NETTO` (jak `--pozycja` w CLI),
    `kwota_zaplaty` dotyczy ZAL; co puste, to brak w zleceniu, a adapter odmawia, gdy zestaw
    nie pasuje do rodzaju faktury. Odmowa formularza kończy się 400 przed kolejką."""
    token = operacje.sprawdz_token(token_operacji)
    if not numer_korygowanej.strip():
        raise HTTPException(status_code=400, detail="Podaj numer faktury korygowanej.")
    if typ_korekty not in _TYPY_KOREKTY:
        raise HTTPException(status_code=400, detail="Typ korekty: 1 albo 2 (TypKorekty z FA(3)).")
    if not data_wystawienia.strip():
        raise HTTPException(status_code=400, detail="Podaj datę wystawienia korekty.")
    if przyczyna_od_wystawienia not in _PRZYCZYNY_OD_WYSTAWIENIA:
        raise HTTPException(status_code=400, detail="Przyczyna od wystawienia: tak, nie albo nic.")
    with otworz(request, EKRAN) as kon:
        srodowisko = srodowisko_ksef(kon.sesja, kon.cfg)
        sprawdz_potwierdzenie(potwierdzenie, _fraza(srodowisko, numer_korygowanej.strip()))
        wiersze_pozycji = [linia.strip() for linia in pozycje.splitlines() if linia.strip()]
        parametry: dict[str, Any] = {
            "numer_korygowanej": numer_korygowanej.strip(),
            "srodowisko": srodowisko,
            "pozycje": wiersze_pozycji or None,
            "kwota_zaplaty": kwota_zaplaty.strip() or None,
            "przyczyna": przyczyna,
            "typ_korekty": int(typ_korekty),
            "data_wystawienia": data_wystawienia.strip(),
            "termin": termin.strip() or None,
            "przyczyna_od_wystawienia": _PRZYCZYNY_OD_WYSTAWIENIA[przyczyna_od_wystawienia],
            "data_przyczyny": data_przyczyny.strip() or None,
            "potwierdzono_9a": potwierdzam_9a == "tak",
        }
        try:
            zadanie = kolejka.zlec(
                kon.conn,
                token,
                "faktura_korekta",
                parametry,
                kontekst=kon.kontekst(f"strona: korekta faktury {numer_korygowanej.strip()} ({srodowisko})"),
            )
        except KolejkaError as blad:
            status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
            return fragment_zadania(request, None, blad=str(blad), status=status)
    return fragment_zadania(request, zadanie)
