"""Ekran „OSS” na stronie: procedura OSS przy sprzedaży na odległość do konsumentów w innych
państwach UE (art. 130a-130d ustawy o VAT): próg i rejestracja, kurs EBC, deklaracja VIU-DO za
kwartał z kwotami do przepisania i odnotowanie złożenia.

Ekran niczego nie liczy: stan, wydruk i zapisy przychodzą z tych samych funkcji co okno i CLI
`oss` (`polecenia.*_oss`, `wydruk_viu_do`, `zloz_viu_do`). Zapisy są lokalne: jednorazowy token
i `uruchom`, bez sieci i bez kolejki. Program niczego nie wysyła do urzędu.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo.bledy import NieprawidloweDaneError, OssError
from eliczydlo.klienci import polecenia
from eliczydlo.web import operacje
from eliczydlo.web.akcje import potwierdz, uruchom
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


def _rok_kwoty(rok: str) -> int:
    if not rok.strip().isdigit():
        raise OssError("Podaj rok, za który wpisujesz kwotę (liczbę, np. 2027).", kod="oss.kwota_spoza_faktur_rok")
    return int(rok)


def _rok_ioss(rok: str) -> int:
    if not rok.strip().isdigit():
        raise OssError("Podaj rok deklaracji IOSS (liczbę, np. 2027).", kod="ioss.rok")
    return int(rok)


def _miesiac_ioss(miesiac: str) -> int:
    # Pusty miesiąc to brak wyboru, nie „1”: program nie zgaduje miesiąca deklaracji.
    if miesiac not in MIESIACE:
        raise OssError("Wybierz miesiąc (1-12).", kod="ioss.miesiac")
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
    ioss_miesiac: str = "",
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
        elif ioss_co in ("deklaracja", "ewidencja", "zestawienie"):
            try:
                if ioss_co == "deklaracja":
                    ioss_tekst = polecenia.wydruk_ioss(
                        kon.cfg,
                        kon.conn,
                        rok=_rok_ioss(ioss_rok),
                        miesiac=_miesiac_ioss(ioss_miesiac),
                        kontekst=kon.kontekst("oss: deklaracja IOSS"),
                    )
                elif ioss_co == "zestawienie":
                    ioss_tekst = polecenia.lista_zestawienia_ioss(
                        kon.cfg,
                        kon.conn,
                        rok=_rok_ioss(ioss_rok),
                        miesiac=_miesiac_ioss(ioss_miesiac),
                        kontekst=kon.kontekst("oss: zestawienie IOSS za miesiąc"),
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
            "token_korekta": operacje.nowy_token(),
            "token_kurs": operacje.nowy_token(),
            "token_kwota": operacje.nowy_token(),
            "token_kwota_usun": operacje.nowy_token(),
            "token_zloz": operacje.nowy_token(),
            "token_przelicz": operacje.nowy_token(),
            "ioss_tekst": ioss_tekst,
            "ioss_dzien": ioss_dzien.strip() or dzien,
            "ioss_rok": ioss_rok,
            "ioss_miesiac": ioss_miesiac,
            "miesiace": MIESIACE,
            "token_ioss_zgloszenie": operacje.nowy_token(),
            "token_ioss_koniec": operacje.nowy_token(),
            "token_ioss_zloz": operacje.nowy_token(),
            "token_ioss_zestawienie": operacje.nowy_token(),
            "token_ioss_usun": operacje.nowy_token(),
            "token_ioss_brak": operacje.nowy_token(),
            "token_ioss_brak_cofnij": operacje.nowy_token(),
        }
        return strona_ekranu(request, kon, "oss/oss.html", kontekst)


@router.post(f"{EKRAN.sciezka}/rejestracja")
def rejestracja(
    request: Request,
    token_operacji: str = Form(""),
    data_rejestracji: str = Form(""),
    potwierdzenie: str = Form(""),
    potwierdz_zamkniete: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        # Data rejestracji decyduje, od kiedy sprzedaż do konsumentów w UE idzie w kraju konsumenta, więc
        # zapis idzie dopiero po wpisaniu tej daty w potwierdzeniu (tak jak w oknie).
        potwierdz(potwierdzenie, f"ZAREJESTRUJ OSS OD {data_rejestracji.strip()}")
        tekst = polecenia.zarejestruj_oss(
            kon.cfg,
            kon.conn,
            data_rejestracji=data_rejestracji,
            potwierdz_zamkniete=bool(potwierdz_zamkniete),
            kontekst=kon.kontekst("oss: rejestracja"),
        )
        return [f"Rejestracja w OSS od {data_rejestracji.strip()} zapisana.", *tekst.splitlines()]

    return uruchom(
        request,
        EKRAN,
        operacja="oss_rejestracja",
        tytul="Rejestracja w OSS",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/korekta")
def korekta(
    request: Request,
    token_operacji: str = Form(""),
    data_rejestracji: str = Form(""),
    data_zakonczenia: str = Form(""),
    usun_zakonczenie: str = Form(""),
    potwierdzenie: str = Form(""),
    potwierdz_zamkniete: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        # Zmiana dat przelicza wiersze rejestru VAT, więc zapis idzie dopiero po potwierdzeniu (jak w oknie).
        potwierdz(potwierdzenie, "POPRAW REJESTRACJE OSS")
        tekst = polecenia.korekta_rejestracji_oss(
            kon.cfg,
            kon.conn,
            data_rejestracji=data_rejestracji,
            data_zakonczenia=data_zakonczenia,
            usun_zakonczenie=bool(usun_zakonczenie),
            potwierdz_zamkniete=bool(potwierdz_zamkniete),
            kontekst=kon.kontekst("oss: korekta rejestracji"),
        )
        return ["Data rejestracji i zakończenia w OSS poprawiona.", *tekst.splitlines()]

    return uruchom(
        request,
        EKRAN,
        operacja="oss_korekta_rejestracji",
        tytul="Korekta rejestracji w OSS",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
        ustawia_stan=True,
    )


@router.post(f"{EKRAN.sciezka}/przelicz-wiersze")
def przelicz_wiersze(request: Request, token_operacji: str = Form("")) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        wynik = polecenia.przelicz_wiersze_oss(kon.cfg, kon.conn, kontekst=kon.kontekst("oss: przelicz wiersze"))
        return wynik.split("\n")

    return uruchom(
        request,
        EKRAN,
        operacja="oss_przelicz_wiersze",
        tytul="Przelicz wiersze rejestru VAT",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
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
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/kwota-spoza-faktur")
def kwota_spoza_faktur(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    kwota: str = Form(""),
    do_dnia: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        rok_nr = _rok_kwoty(rok)
        polecenia.zapisz_kwote_spoza_faktur_oss(
            kon.cfg,
            kon.conn,
            rok=rok_nr,
            kwota=kwota,
            do_dnia=do_dnia,
            kontekst=kon.kontekst("oss: kwota sprzedaży spoza faktur"),
        )
        return [f"Kwota spoza faktur za {rok_nr} zapisana, obejmuje sprzedaż do {do_dnia.strip()}."]

    return uruchom(
        request,
        EKRAN,
        operacja="oss_kwota_spoza_faktur",
        tytul=f"Kwota sprzedaży spoza faktur za {rok.strip()}",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/kwota-spoza-faktur-usun")
def kwota_spoza_faktur_usun(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    do_dnia: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        rok_nr = _rok_kwoty(rok)
        polecenia.usun_kwote_spoza_faktur_oss(
            kon.cfg,
            kon.conn,
            rok=rok_nr,
            do_dnia=do_dnia,
            kontekst=kon.kontekst("oss: cofnięcie kwoty spoza faktur"),
        )
        return [f"Wpis kwoty spoza faktur za {do_dnia.strip()} cofnięty."]

    return uruchom(
        request,
        EKRAN,
        operacja="oss_kwota_spoza_faktur_usun",
        tytul=f"Cofnięcie kwoty spoza faktur za {do_dnia.strip()}",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/zloz")
def zloz(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    kwartal: str = Form(""),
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
            dzisiaj=kon.teraz.date(),
            kontekst=kon.kontekst("oss: złożenie VIU-DO"),
        )
        return [
            f"Złożenie VIU-DO odnotowane za {kwartal_nr}. kwartał {rok_nr} r.: wpis rejestru złożeń id={wpis_id}."
        ]

    return uruchom(
        request,
        EKRAN,
        operacja="oss_zloz",
        tytul=f"Złożenie VIU-DO za {rok.strip()} K{kwartal}",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/ioss-zgloszenie")
def ioss_zgloszenie(
    request: Request,
    token_operacji: str = Form(""),
    numer_im: str = Form(""),
    data_zgloszenia: str = Form(""),
    posrednik: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    # Zgłoszenia nie da się w programie zmienić ani powtórzyć, więc fraza z numerem IM i dniem idzie
    # przed zapis (jak w oknie). Ten sam tekst pokazuje się na formularzu, przed wysłaniem.
    numer = numer_im.strip().upper()

    def wykonaj(kon: KontekstEkranu) -> list[str]:
        potwierdz(potwierdzenie, ioss_fraza_zgloszenia(numer, data_zgloszenia.strip()))
        polecenia.zarejestruj_ioss(
            kon.cfg,
            kon.conn,
            numer_im=numer,
            data_zgloszenia=data_zgloszenia,
            posrednik_numer_im=posrednik.strip() or None,
            kontekst=kon.kontekst("oss: zgłoszenie IOSS"),
        )
        return [f"Zgłoszenie IOSS z numerem IM {numer} zapisane."]

    return uruchom(
        request,
        EKRAN,
        operacja="ioss_zgloszenie",
        tytul="Zgłoszenie IOSS",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/ioss-koniec")
def ioss_koniec(
    request: Request,
    token_operacji: str = Form(""),
    data_zakonczenia: str = Form(""),
    cofnij: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Koniec identyfikacji IOSS (jak CLI `oss ioss-koniec`): zapis daty albo jej cofnięcie. Potwierdza frazą, bo od daty
    zależą karty deklaracji i odmowy zapisu sprzedaży."""
    dzien = data_zakonczenia.strip()

    def wykonaj(kon: KontekstEkranu) -> list[str]:
        if cofnij:
            potwierdz(potwierdzenie, "COFNIJ KONIEC IOSS")
            polecenia.cofnij_date_zakonczenia_ioss(kon.cfg, kon.conn, kontekst=kon.kontekst("oss: koniec IOSS cofnięty"))
            return ["Koniec identyfikacji IOSS cofnięty, identyfikacja trwa."]
        potwierdz(potwierdzenie, ioss_fraza_konca(dzien))
        try:
            data_konca = date.fromisoformat(dzien)
        except ValueError as blad:
            raise NieprawidloweDaneError("Data końca w formacie RRRR-MM-DD.") from blad
        polecenia.zapisz_date_zakonczenia_ioss(
            kon.cfg,
            kon.conn,
            data_zakonczenia=data_konca,
            kontekst=kon.kontekst(f"oss: koniec IOSS {dzien}"),
        )
        return [f"Koniec identyfikacji IOSS ustawiony na {dzien}."]

    return uruchom(
        request,
        EKRAN,
        operacja="ioss_koniec",
        tytul="Koniec identyfikacji IOSS",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
    )


def ioss_fraza_konca(data_zakonczenia: str) -> str:
    """Fraza potwierdzenia końca identyfikacji IOSS: dzień, tak jak zapisze go usługa."""
    return f"KONIEC IOSS OD {data_zakonczenia}"


def ioss_fraza_zgloszenia(numer_im: str, data_zgloszenia: str) -> str:
    """Fraza potwierdzenia zgłoszenia IOSS: numer IM i dzień, tak jak zapisze je usługa."""
    return f"ZGŁOS IOSS {numer_im} OD {data_zgloszenia}"


@router.post(f"{EKRAN.sciezka}/ioss-brak-sprzedazy-cofnij")
def ioss_brak_sprzedazy_cofnij(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    miesiac: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        rok_nr = _rok_ioss(rok)
        miesiac_nr = _miesiac_ioss(miesiac)
        polecenia.cofnij_brak_sprzedazy_ioss(
            kon.cfg,
            kon.conn,
            rok=rok_nr,
            miesiac=miesiac_nr,
            kontekst=kon.kontekst("oss: cofnięcie potwierdzenia braku sprzedaży IOSS"),
        )
        return [f"Potwierdzenie braku sprzedaży IOSS za {miesiac_nr:02d}.{rok_nr} cofnięte."]

    return uruchom(
        request,
        EKRAN,
        operacja="ioss_brak_sprzedazy_cofnij",
        tytul=f"Cofnięcie potwierdzenia braku sprzedaży IOSS za {rok.strip()}-{miesiac}",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/ioss-zloz")
def ioss_zloz(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    miesiac: str = Form(""),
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
            dzisiaj=kon.teraz.date(),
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
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/ioss-zestawienie-dodaj")
def ioss_zestawienie_dodaj(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    miesiac: str = Form(""),
    kraj: str = Form(""),
    stawka: str = Form(""),
    netto: str = Form(""),
    waluta: str = Form("EUR"),
    kurs: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        rok_nr = _rok_ioss(rok)
        miesiac_nr = _miesiac_ioss(miesiac)
        wpis_id = polecenia.zapisz_zestawienie_ioss(
            kon.cfg,
            kon.conn,
            rok=rok_nr,
            miesiac=miesiac_nr,
            kraj=kraj,
            stawka_panstwa=stawka,
            netto=netto,
            waluta=waluta,
            kurs_pln=kurs.strip() or None,
            kontekst=kon.kontekst("oss: zestawienie IOSS"),
        )
        return [f"Zestawienie IOSS: wpis nr {wpis_id} za {miesiac_nr:02d}.{rok_nr} zapisany."]

    return uruchom(
        request,
        EKRAN,
        operacja="ioss_zestawienie_dodaj",
        tytul=f"Wpis zestawienia IOSS za {rok.strip()}-{miesiac}",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
    )


def _numer_wpisu_ioss(napis: str) -> int:
    if not napis.strip().isdigit():
        raise OssError("Podaj numer wpisu z listy zestawienia (liczbę).", kod="ioss.brak_wpisu")
    return int(napis)


@router.post(f"{EKRAN.sciezka}/ioss-zestawienie-usun/podglad")
def ioss_zestawienie_usun_podglad(request: Request, id_wpisu: str = Form("")) -> Response:
    """Krok 1 usunięcia wpisu zestawienia IOSS: opis wpisu z usługi, bez usuwania. Formularz z frazą jest dopiero tutaj."""
    with otworz(request, EKRAN) as kon:
        try:
            numer = _numer_wpisu_ioss(id_wpisu)
            opis = polecenia.opis_wpisu_zestawienia_ioss(
                kon.cfg,
                kon.conn,
                id_wpisu=numer,
                kontekst=kon.kontekst("oss: podgląd wpisu zestawienia IOSS"),
            )
        except OssError as blad:
            return strona_ekranu(
                request, kon, "oss/podglad_usuniecia_ioss.html", {"blad": str(blad)}, status=400
            )
        kontekst = {"numer": numer, "opis": opis, "token": operacje.nowy_token()}
        return strona_ekranu(request, kon, "oss/podglad_usuniecia_ioss.html", kontekst)


@router.post(f"{EKRAN.sciezka}/ioss-zestawienie-usun")
def ioss_zestawienie_usun(
    request: Request,
    token_operacji: str = Form(""),
    id_wpisu: str = Form(""),
    pokazany_opis: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        numer = _numer_wpisu_ioss(id_wpisu)
        potwierdz(potwierdzenie, f"USUŃ WPIS IOSS {numer}")
        # Usługa porównuje pokazany opis z wpisem przed usunięciem, więc odmowa idzie tak samo z okna i z CLI.
        polecenia.usun_zestawienie_ioss(
            kon.cfg,
            kon.conn,
            id_wpisu=numer,
            pokazany_opis=pokazany_opis,
            kontekst=kon.kontekst("oss: usunięcie wpisu zestawienia IOSS"),
        )
        return [f"Zestawienie IOSS: usunięto {pokazany_opis}."]

    return uruchom(
        request,
        EKRAN,
        operacja="ioss_zestawienie_usun",
        tytul=f"Usunięcie wpisu zestawienia IOSS nr {id_wpisu.strip()}",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/ioss-brak-sprzedazy")
def ioss_brak_sprzedazy(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    miesiac: str = Form(""),
    potwierdzono: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        rok_nr = _rok_ioss(rok)
        miesiac_nr = _miesiac_ioss(miesiac)
        polecenia.potwierdz_brak_sprzedazy_ioss(
            kon.cfg,
            kon.conn,
            rok=rok_nr,
            miesiac=miesiac_nr,
            potwierdzono=potwierdzono,
            kontekst=kon.kontekst("oss: potwierdzenie braku sprzedaży IOSS"),
            dzisiaj=kon.teraz.date(),
        )
        return [
            f"Brak sprzedaży IOSS za {miesiac_nr:02d}.{rok_nr} potwierdzony {potwierdzono.strip()}."
        ]

    return uruchom(
        request,
        EKRAN,
        operacja="ioss_brak_sprzedazy",
        tytul=f"Potwierdzenie braku sprzedaży IOSS za {rok.strip()}-{miesiac}",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
    )
