"""Ekran „OSS” na stronie: procedura OSS przy sprzedaży na odległość do konsumentów w innych
państwach UE (art. 130a-130d ustawy o VAT): próg i rejestracja, kurs EBC, deklaracja VIU-DO za
kwartał z kwotami do przepisania i odnotowanie złożenia.

Ekran niczego nie liczy: stan, wydruk i zapisy przychodzą z tych samych funkcji co okno i CLI
`oss` (`polecenia.*_oss`, `wydruk_viu_do`, `zloz_viu_do`). Zapisy są lokalne: jednorazowy token
i `uruchom`, bez sieci i bez kolejki. Program niczego nie wysyła do urzędu.
"""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo.bledy import OssError
from eliczydlo.klienci import polecenia
from eliczydlo.web import operacje
from eliczydlo.web.akcje import uruchom
from eliczydlo.web.ekrany import Ekran, KontekstEkranu, otworz, strona_ekranu
from eliczydlo.web.formaty import ODMOWY_DOMENOWE, opis_odmowy

router = APIRouter()
EKRAN = Ekran(klucz="oss", sciezka="/oss")

KWARTALY = ("1", "2", "3", "4")


def _rok_i_kwartal(rok: str, kwartal: str) -> tuple[int, int]:
    if not rok.strip().isdigit():
        raise OssError("Podaj rok deklaracji VIU-DO (liczbę, np. 2027).", kod="oss.rok")
    if kwartal not in KWARTALY:
        raise OssError("Kwartał to 1, 2, 3 albo 4.", kod="oss.kwartal")
    return int(rok), int(kwartal)


@router.get(EKRAN.sciezka)
def oss(request: Request, na_dzien: str = "", rok: str = "", kwartal: str = "1") -> Response:
    with otworz(request, EKRAN) as kon:
        dzien = na_dzien.strip() or kon.teraz.date().isoformat()
        blad = ""
        stan = ""
        deklaracja = ""
        try:
            stan = polecenia.stan_oss(kon.cfg, kon.conn, na_dzien=dzien, kontekst=kon.kontekst("oss: stan progu"))
        except ODMOWY_DOMENOWE as wyjatek:
            blad = opis_odmowy(wyjatek)
        if rok.strip():
            try:
                rok_nr, kwartal_nr = _rok_i_kwartal(rok, kwartal)
                deklaracja = polecenia.wydruk_viu_do(
                    kon.cfg,
                    kon.conn,
                    rok=rok_nr,
                    kwartal=kwartal_nr,
                    kontekst=kon.kontekst("oss: deklaracja VIU-DO"),
                )
            except ODMOWY_DOMENOWE as wyjatek:
                blad = opis_odmowy(wyjatek)
        kontekst = {
            "dzien": dzien,
            "stan": stan,
            "rok": rok,
            "kwartal": kwartal,
            "kwartaly": KWARTALY,
            "deklaracja": deklaracja,
            "blad": blad,
            "csrf": kon.csrf,
            "token_rejestracja": operacje.nowy_token(),
            "token_kurs": operacje.nowy_token(),
            "token_zloz": operacje.nowy_token(),
        }
        return strona_ekranu(request, kon, "oss/oss.html", kontekst)


@router.post(f"{EKRAN.sciezka}/rejestracja")
def rejestracja(
    request: Request, token_operacji: str = Form(""), data_rejestracji: str = Form("")
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        polecenia.zarejestruj_oss(
            kon.cfg, kon.conn, data_rejestracji=data_rejestracji, kontekst=kon.kontekst("oss: rejestracja")
        )
        return [f"Rejestracja w OSS od {data_rejestracji.strip()} zapisana."]

    return uruchom(
        request,
        EKRAN,
        operacja="oss_rejestracja",
        tytul="Rejestracja w OSS",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/kurs-ebc")
def kurs_ebc(
    request: Request,
    token_operacji: str = Form(""),
    dzien: str = Form(""),
    kurs: str = Form(""),
    zrodlo: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        polecenia.ustaw_kurs_ebc_oss(
            kon.cfg,
            kon.conn,
            dzien=dzien,
            kurs=kurs,
            zrodlo=zrodlo,
            kontekst=kon.kontekst("oss: kurs EBC"),
        )
        return [f"Kurs EBC z {dzien.strip()} zapisany."]

    return uruchom(
        request,
        EKRAN,
        operacja="oss_kurs_ebc",
        tytul="Kurs EBC do OSS",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/zloz")
def zloz(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    kwartal: str = Form("1"),
    zlozono: str = Form(""),
    identyfikator: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        rok_nr, kwartal_nr = _rok_i_kwartal(rok, kwartal)
        wpis_id = polecenia.zloz_viu_do(
            kon.cfg,
            kon.conn,
            rok=rok_nr,
            kwartal=kwartal_nr,
            zlozono=zlozono,
            identyfikator=identyfikator.strip() or None,
            kontekst=kon.kontekst("oss: złożenie VIU-DO"),
        )
        return [f"Złożenie VIU-DO odnotowane: wpis rejestru złożeń id={wpis_id}."]

    return uruchom(
        request,
        EKRAN,
        operacja="oss_zloz",
        tytul=f"Złożenie VIU-DO za {rok.strip()} K{kwartal}",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )
