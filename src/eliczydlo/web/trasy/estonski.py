"""Ekran „Estoński CIT” na stronie: warunki wejścia, zawiadomienie ZAW-RD, podstawa ryczałtu,
wpłaty i deklaracja CIT-8E. Odpowiednik `gui/screens/estonski.py`.

Program nie wybiera formy za spółkę i nie zgaduje warunku ani stawki: każdą odpowiedź wpisuje
człowiek, a odmowę (warunek niespełniony, termin, nadpłata, brak imienia) wydaje usługa
`uslugi.estonski`, ta sama co okno i CLI.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.kwoty import kwota_groszy, parsuj_kwote
from eliczydlo.klienci import polecenia
from eliczydlo.podatki import estonski as podatki_estonski
from eliczydlo.web import formaty, operacje
from eliczydlo.web.akcje import Wynik, uruchom
from eliczydlo.web.ekrany import Ekran, KontekstEkranu, otworz, strona_ekranu
from eliczydlo.web.pobieranie import dozwolone_korzenie, odpowiedz_plikiem

router = APIRouter()
EKRAN = Ekran(klucz="estonski", sciezka="/estonski")
_SKROT_SHA256 = re.compile(r"[0-9a-f]{64}")
_TYTUL = "Estoński CIT"
_TOKENY = ("oswiadczenia", "zawiadomienie", "status", "podstawa", "podstawa_usun", "zaplata", "wplata_cofnij", "cit8e")


def _data(napis: str, nazwa: str) -> date:
    try:
        return date.fromisoformat(napis.strip())
    except ValueError as blad:
        raise NieprawidloweDaneError(
            f"Pole „{nazwa}”: {napis.strip()!r} nie jest datą w zapisie RRRR-MM-DD.",
            kod="web.estonski_data",
        ) from blad


def _liczba(napis: str, nazwa: str) -> int:
    try:
        return int(napis.strip())
    except ValueError as blad:
        raise NieprawidloweDaneError(f"Pole „{nazwa}” musi być liczbą całkowitą.", kod="web.estonski_liczba") from blad


def _rok_zysku(napis: str) -> int | None:
    czysty = napis.strip()
    return None if not czysty else _liczba(czysty, "rok zysku")


@router.get(EKRAN.sciezka)
def estonski(request: Request, rok: str = "") -> Response:
    with otworz(request, EKRAN) as kon:
        rok_wybrany = int(rok) if rok.strip().isdigit() else kon.teraz.year
        zestawienie = polecenia.zestawienie_estonski(
            kon.cfg, kon.conn, rok=rok_wybrany, kontekst=kon.kontekst("strona: zestawienie estoński CIT")
        )
        widok = {
            "rok": rok_wybrany,
            "warunki": [(o.kod, o.tekst, o.podstawa) for o in podatki_estonski.OSWIADCZENIA],
            "statusy": list(podatki_estonski.ETYKIETY_STATUSU.items()),
            "rodzaje": list(podatki_estonski.ETYKIETY_RODZAJU.items()),
            "zawiadomienia": [
                {"od": z.okres_od.isoformat(), "zlozenie": z.data_zlozenia.isoformat()}
                for z in zestawienie.zawiadomienia
            ],
            "stawka_roku": (
                "brak potwierdzenia, program nie przenosi stawki z poprzedniego roku"
                if zestawienie.status_stawki is None
                else podatki_estonski.ETYKIETY_STATUSU[zestawienie.status_stawki]
            ),
            "podstawy": [
                {
                    "id": p.id,
                    "rodzaj": podatki_estonski.ETYKIETY_RODZAJU[p.rodzaj],
                    "data": p.data.isoformat(),
                    "rok_zysku": "" if p.rok_zysku is None else str(p.rok_zysku),
                    "kwota": formaty.kwota(kwota_groszy(p.kwota_grosze)),
                    "ryczalt": formaty.kwota(kwota_groszy(p.ryczalt_grosze)),
                    "zaplacono": formaty.kwota(kwota_groszy(p.zaplacono_grosze)),
                    "termin": p.termin_wplaty.isoformat(),
                    "opis": p.opis,
                }
                for p in zestawienie.podstawy
            ],
            "tokeny": {nazwa: operacje.nowy_token() for nazwa in _TOKENY},
        }
    return strona_ekranu(request, kon, "estonski/strona.html", widok)


@router.post("/estonski/oswiadczenia")
def oswiadczenia(
    request: Request,
    token_operacji: str = Form(""),
    od: str = Form(""),
    przychody_pasywne_ponizej_50: str = Form(""),
    zatrudnienie_lub_wydatki: str = Form(""),
    wspolnicy_osoby_fizyczne: str = Form(""),
    brak_udzialow_w_innych_podmiotach: str = Form(""),
    brak_sprawozdan_msr: str = Form(""),
    brak_wylaczen_art_28k: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        okres_od = _data(od, "od")
        # Pole niezaznaczone to „nie”: przeglądarka nie wysyła niezaznaczonego pola wyboru.
        odpowiedzi = {
            "przychody_pasywne_ponizej_50": przychody_pasywne_ponizej_50 == "tak",
            "zatrudnienie_lub_wydatki": zatrudnienie_lub_wydatki == "tak",
            "wspolnicy_osoby_fizyczne": wspolnicy_osoby_fizyczne == "tak",
            "brak_udzialow_w_innych_podmiotach": brak_udzialow_w_innych_podmiotach == "tak",
            "brak_sprawozdan_msr": brak_sprawozdan_msr == "tak",
            "brak_wylaczen_art_28k": brak_wylaczen_art_28k == "tak",
        }
        polecenia.zapisz_oswiadczenia_estonski(
            kon.cfg, kon.conn, kontekst=kon.kontekst("strona: estoński, oświadczenia"),
            okres_od=okres_od, odpowiedzi=odpowiedzi,
        )
        return Wynik((f"Zapisano odpowiedzi na warunki wejścia za okres od {okres_od.isoformat()}.",))

    return uruchom(
        request, EKRAN, operacja="estonski_oswiadczenia", odmowa_zwalnia_token=True, tytul=_TYTUL, token=token_operacji,
        wykonaj=wykonaj, odswiez=EKRAN.sciezka,
        odswiez_sam=True,
    )


@router.post("/estonski/zawiadomienie")
def zawiadomienie(
    request: Request,
    token_operacji: str = Form(""),
    od: str = Form(""),
    data_zlozenia: str = Form(""),
    stawka: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        okres_od = _data(od, "od")
        zaw = polecenia.zloz_zawiadomienie_estonski(
            kon.cfg, kon.conn, kontekst=kon.kontekst("strona: estoński, ZAW-RD"),
            okres_od=okres_od, data_zlozenia=_data(data_zlozenia, "data złożenia"),
            status_stawki=stawka.strip(), dzisiaj=kon.teraz.date(),
        )
        return Wynik((f"Zawiadomienie ZAW-RD zapisane: ryczałt od {zaw.okres_od.isoformat()}.",))

    return uruchom(
        request, EKRAN, operacja="estonski_zawiadomienie", odmowa_zwalnia_token=True, tytul=_TYTUL, token=token_operacji,
        wykonaj=wykonaj, odswiez=EKRAN.sciezka,
        odswiez_sam=True,
    )


@router.post("/estonski/status")
def status_stawki(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    stawka: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        wynik = polecenia.zapisz_status_roku_estonski(
            kon.cfg, kon.conn, kontekst=kon.kontekst(f"strona: estoński, status stawki za {rok}"),
            rok=_liczba(rok, "rok"), status_stawki=stawka.strip(),
        )
        return Wynik((
            f"Status stawki za {wynik.rok} rok zapisany: {podatki_estonski.ETYKIETY_STATUSU[wynik.status_stawki]}.",
        ))

    return uruchom(
        request, EKRAN, operacja="estonski_status", odmowa_zwalnia_token=True, tytul=_TYTUL, token=token_operacji,
        wykonaj=wykonaj, odswiez=EKRAN.sciezka,
        odswiez_sam=True,
    )


@router.post("/estonski/podstawa")
def podstawa(
    request: Request,
    token_operacji: str = Form(""),
    rodzaj: str = Form(""),
    data: str = Form(""),
    kwota: str = Form(""),
    rok_zysku: str = Form(""),
    opis: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        wynik = polecenia.dodaj_podstawe_estonski(
            kon.cfg, kon.conn, kontekst=kon.kontekst("strona: estoński, podstawa ryczałtu"),
            rodzaj=rodzaj.strip(), data=_data(data, "data"), kwota=parsuj_kwote(kwota),
            rok_zysku=_rok_zysku(rok_zysku), opis=opis,
        )
        linie = [
            (
                f"Pozycja nr {wynik.podstawa.id}: ryczałt {formaty.kwota(kwota_groszy(wynik.podstawa.ryczalt_grosze))}, "
                f"wpłata do {wynik.podstawa.termin_wplaty.strftime('%d.%m.%Y')}."
            ),
        ]
        linie.extend(f"Uwaga: {o}" for o in wynik.ostrzezenia)
        return Wynik(tuple(linie))

    return uruchom(
        request, EKRAN, operacja="estonski_podstawa", odmowa_zwalnia_token=True, tytul=_TYTUL, token=token_operacji,
        wykonaj=wykonaj, odswiez=EKRAN.sciezka,
        odswiez_sam=True,
    )


@router.post("/estonski/podstawa/usun")
def podstawa_usun(
    request: Request,
    token_operacji: str = Form(""),
    podstawa_id: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        pozycja = polecenia.usun_podstawe_estonski(
            kon.cfg, kon.conn, kontekst=kon.kontekst("strona: estoński, usunięcie pozycji podstawy"),
            podstawa_id=_liczba(podstawa_id, "pozycja"),
        )
        return Wynik((f"Pozycja nr {pozycja.id} usunięta; została w dzienniku zdarzeń.",))

    return uruchom(
        request, EKRAN, operacja="estonski_podstawa_usun", odmowa_zwalnia_token=True, tytul=_TYTUL, token=token_operacji,
        wykonaj=wykonaj, odswiez=EKRAN.sciezka,
        odswiez_sam=True,
    )


@router.post("/estonski/zaplata")
def zaplata(
    request: Request,
    token_operacji: str = Form(""),
    podstawa_id: str = Form(""),
    kwota: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        pozycja = polecenia.zaplac_podstawe_estonski(
            kon.cfg, kon.conn, kontekst=kon.kontekst("strona: estoński, wpłata ryczałtu"),
            podstawa_id=_liczba(podstawa_id, "pozycja"), kwota_zl=_liczba(kwota, "kwota"),
        )
        return Wynik((
            (
                f"Wpłata zapisana: pozycja nr {pozycja.id}, zapłacono "
                f"{formaty.kwota(kwota_groszy(pozycja.zaplacono_grosze))} z {formaty.kwota(kwota_groszy(pozycja.ryczalt_grosze))}."
            ),
        ))

    return uruchom(
        request, EKRAN, operacja="estonski_zaplata", odmowa_zwalnia_token=True, tytul=_TYTUL, token=token_operacji,
        wykonaj=wykonaj, odswiez=EKRAN.sciezka,
        odswiez_sam=True,
    )


@router.post("/estonski/cit8e/pobierz")
def cit8e_pobierz(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    imie: str = Form(""),
    nazwisko: str = Form(""),
    data_wypelnienia: str = Form(""),
    sha256: str = Form(""),
) -> Response:
    """Oddaje plik CIT-8E zapisany tą samą funkcją co `/estonski/cit8e`. Plik powstaje od nowa; gdy
    dane zmieniły się od wydruku (inny SHA-256), plik nie jest oddawany."""
    if not _SKROT_SHA256.fullmatch(sha256):
        raise HTTPException(status_code=400, detail="Zły skrót SHA-256 pliku.")
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:
        try:
            wynik = polecenia.cit8e_estonski(
                kon.cfg, kon.conn, kontekst=kon.kontekst(f"strona: estoński, CIT-8E za {rok} (pobranie)"),
                rok=_liczba(rok, "rok"), imie=imie, nazwisko=nazwisko,
                data_wypelnienia=_data(data_wypelnienia, "data wypełnienia"),
            )
        except NieprawidloweDaneError as blad:
            raise HTTPException(status_code=409, detail=str(blad)) from blad
        if hashlib.sha256(wynik.xml_bytes).hexdigest() != sha256:
            raise HTTPException(
                status_code=409,
                detail="Dane zmieniły się od wydruku (inny SHA-256). Plik zapisano na nowo; sprawdź go i pobierz ponownie.",
            )
        return odpowiedz_plikiem(wynik.sciezka, korzenie=dozwolone_korzenie(kon.cfg))


@router.post("/estonski/wplata/cofnij")
def wplata_cofnij(
    request: Request,
    token_operacji: str = Form(""),
    podstawa_id: str = Form(""),
    kwota: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        pozycja = polecenia.cofnij_wplate_estonski(
            kon.cfg, kon.conn, kontekst=kon.kontekst("strona: estoński, cofnięcie wpłaty ryczałtu"),
            podstawa_id=_liczba(podstawa_id, "pozycja"), kwota_zl=_liczba(kwota, "kwota"),
        )
        return Wynik((
            (
                f"Wpłata cofnięta: pozycja nr {pozycja.id}, zapłacono "
                f"{formaty.kwota(kwota_groszy(pozycja.zaplacono_grosze))} z {formaty.kwota(kwota_groszy(pozycja.ryczalt_grosze))}."
            ),
        ))

    return uruchom(
        request, EKRAN, operacja="estonski_wplata_cofnij", odmowa_zwalnia_token=True, tytul=_TYTUL, token=token_operacji,
        wykonaj=wykonaj, odswiez=EKRAN.sciezka,
    )


@router.post("/estonski/cit8e")
def cit8e(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    imie: str = Form(""),
    nazwisko: str = Form(""),
    data_wypelnienia: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        wynik = polecenia.cit8e_estonski(
            kon.cfg, kon.conn, kontekst=kon.kontekst(f"strona: estoński, CIT-8E za {rok}"),
            rok=_liczba(rok, "rok"), imie=imie, nazwisko=nazwisko,
            data_wypelnienia=_data(data_wypelnienia, "data wypełnienia"),
        )
        return Wynik((
            f"CIT-8E za {wynik.rok} zapisany i zwalidowany schematem: {wynik.sciezka.name}.",
            f"SHA-256: {hashlib.sha256(wynik.xml_bytes).hexdigest()}",
        ))

    return uruchom(
        request, EKRAN, operacja="estonski_cit8e", odmowa_zwalnia_token=True, tytul=_TYTUL, token=token_operacji,
        wykonaj=wykonaj, odswiez=EKRAN.sciezka,
        odswiez_sam=True,
    )
