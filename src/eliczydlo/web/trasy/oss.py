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
MIESIACE = tuple(str(m) for m in range(1, 13))


def _rok_i_kwartal(rok: str, kwartal: str) -> tuple[int, int]:
    if not rok.strip().isdigit():
        raise OssError("Podaj rok deklaracji VIU-DO (liczbę, np. 2027).", kod="oss.rok")
    if kwartal not in KWARTALY:
        raise OssError("Kwartał to 1, 2, 3 albo 4.", kod="oss.kwartal")
    return int(rok), int(kwartal)


def _rok_ioss(rok: str) -> int:
    if not rok.strip().isdigit():
        raise OssError("Podaj rok deklaracji IOSS (liczbę, np. 2027).", kod="ioss.rok")
    return int(rok)


def _miesiac_ioss(miesiac: str) -> int:
    if miesiac not in MIESIACE:
        raise OssError("Miesiąc to 1-12.", kod="ioss.miesiac")
    return int(miesiac)


@router.get(EKRAN.sciezka)
def oss(
    request: Request,
    na_dzien: str = "",
    rok: str = "",
    kwartal: str = "1",
    ioss_co: str = "",
    ioss_dzien: str = "",
    ioss_rok: str = "",
    ioss_miesiac: str = "1",
) -> Response:
    with otworz(request, EKRAN) as kon:
        dzien = na_dzien.strip() or kon.teraz.date().isoformat()
        blad = ""
        stan = ""
        deklaracja = ""
        ioss_tekst = ""
        if ioss_co == "stan":
            try:
                ioss_tekst = polecenia.stan_ioss(
                    kon.cfg,
                    kon.conn,
                    na_dzien=ioss_dzien.strip() or dzien,
                    kontekst=kon.kontekst("oss: IOSS stan"),
                )
            except ODMOWY_DOMENOWE as wyjatek:
                blad = opis_odmowy(wyjatek)
        elif ioss_co in ("deklaracja", "ewidencja"):
            try:
                if ioss_co == "deklaracja":
                    ioss_tekst = polecenia.wydruk_ioss(
                        kon.cfg,
                        kon.conn,
                        rok=_rok_ioss(ioss_rok),
                        miesiac=_miesiac_ioss(ioss_miesiac),
                        kontekst=kon.kontekst("oss: deklaracja IOSS"),
                    )
                else:
                    ioss_tekst = polecenia.ewidencja_ioss(
                        kon.cfg,
                        kon.conn,
                        rok=_rok_ioss(ioss_rok),
                        kontekst=kon.kontekst("oss: ewidencja IOSS"),
                    )
            except ODMOWY_DOMENOWE as wyjatek:
                blad = opis_odmowy(wyjatek)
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
            "ioss_tekst": ioss_tekst,
            "ioss_dzien": ioss_dzien.strip() or dzien,
            "ioss_rok": ioss_rok,
            "ioss_miesiac": ioss_miesiac,
            "miesiace": MIESIACE,
            "token_ioss_zgloszenie": operacje.nowy_token(),
            "token_ioss_zloz": operacje.nowy_token(),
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


@router.post(f"{EKRAN.sciezka}/ioss-zgloszenie")
def ioss_zgloszenie(
    request: Request,
    token_operacji: str = Form(""),
    numer_im: str = Form(""),
    data_zgloszenia: str = Form(""),
    posrednik: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        polecenia.zarejestruj_ioss(
            kon.cfg,
            kon.conn,
            numer_im=numer_im,
            data_zgloszenia=data_zgloszenia,
            posrednik_numer_im=posrednik.strip() or None,
            kontekst=kon.kontekst("oss: zgłoszenie IOSS"),
        )
        return [f"Zgłoszenie IOSS z numerem IM {numer_im.strip().upper()} zapisane."]

    return uruchom(
        request,
        EKRAN,
        operacja="ioss_zgloszenie",
        tytul="Zgłoszenie IOSS",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )


@router.post(f"{EKRAN.sciezka}/ioss-zloz")
def ioss_zloz(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    miesiac: str = Form("1"),
    zlozono: str = Form(""),
    identyfikator: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        rok_nr = _rok_ioss(rok)
        miesiac_nr = _miesiac_ioss(miesiac)
        wpis_id = polecenia.zloz_ioss(
            kon.cfg,
            kon.conn,
            rok=rok_nr,
            miesiac=miesiac_nr,
            zlozono=zlozono,
            identyfikator=identyfikator.strip() or None,
            kontekst=kon.kontekst("oss: złożenie VIOSS-DO"),
        )
        return [f"Złożenie VIOSS-DO odnotowane: wpis rejestru złożeń id={wpis_id}."]

    return uruchom(
        request,
        EKRAN,
        operacja="ioss_zloz",
        tytul=f"Złożenie VIOSS-DO za {rok.strip()}-{miesiac}",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )
