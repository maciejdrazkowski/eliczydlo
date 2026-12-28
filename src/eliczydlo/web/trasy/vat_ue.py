"""Ekran „VAT-UE” na stronie: informacja podsumowująca i korekta VAT-UEK za
miesiąc z rejestru sprzedaży, rejestr złożeń, nabycia WNT i importu usług oraz dowody WDT.

Ekran niczego nie liczy: stan i wydruk przychodzą z tych samych funkcji co
okno i CLI `vat-ue` (`polecenia.*_vat_ue`). Operacje zapisu (generowanie
pliku, odnotowanie złożenia, nabycia, stawka krajowa, dowody WDT) są lokalne: jednorazowy token i
`uruchom`, bez sieci i bez kolejki. Program niczego nie wysyła do urzędu; plik
składa się w e-formularzu MF albo w e-Urzędzie Skarbowym.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo.bledy import NieprawidloweDaneError, VatUeError
from eliczydlo.klienci import polecenia
from eliczydlo.podatki import rejestr_regul
from eliczydlo.web import operacje
from eliczydlo.web.akcje import uruchom
from eliczydlo.web.ekrany import Ekran, KontekstEkranu, otworz, strona_ekranu
from eliczydlo.web.formularz_faktury import stawki_vat_do_wyboru
from eliczydlo.uslugi.vat_ue import WpisInformacji
from eliczydlo.web.okres_miesiaca import okres_z_napisu

router = APIRouter()
EKRAN = Ekran(klucz="vat_ue", sciezka="/vat-ue")

RODZAJE = ("VAT-UE", "VAT-UEK")


def _poprzedni_miesiac(dzis: date) -> str:
    """Okres domyślny ekranu: miesiąc poprzedzający bieżący (informacja składana za niego)."""
    if dzis.month == 1:
        return f"{dzis.year - 1:04d}-12"
    return f"{dzis.year:04d}-{dzis.month - 1:02d}"


def _napis_zlozenia(wpis: WpisInformacji) -> str:
    """Trzy stany: złożona, nieskładana i odrzucona przez urząd (nie jest złożona)."""
    if wpis.odrzucone:
        return "odrzucone"
    return "tak" if wpis.zlozono else "NIE"


def _widok_wpisow(kon: KontekstEkranu, okres: str) -> list[dict[str, str]]:
    wpisy = polecenia.pobierz_informacje_vat_ue(kon.cfg, kon.conn, okres, kontekst=kon.kontekst("vat-ue: stan"))
    return [
        {"rodzaj": w.rodzaj, "sha256": w.sha256, "zlozono": _napis_zlozenia(w)}
        for w in wpisy
    ]


def _widok_call_off(kon: KontekstEkranu, okres: str) -> dict[str, object] | None:
    """Lista korekty call-off do formularza: None, gdy za okres nie ma złożonej informacji (nie ma stanu BYŁO)."""
    try:
        lista = polecenia.pobierz_lista_call_off_vat_ue(
            kon.cfg, kon.conn, okres, kontekst=kon.kontekst("vat-ue: lista call-off")
        )
    except VatUeError as blad:
        if blad.kod == "vat_ue.brak_zlozonej":
            return None
        raise
    return {"kod": lista.kod, "opisy": lista.opisy()}


def _pozycje_wywozu(kon: KontekstEkranu, faktura: str) -> list[str]:
    """Lista pozycji 0 WDT albo 0 EX faktury do wpisu stawki krajowej, ta sama co w oknie i CLI."""
    if not faktura:
        return []
    if not faktura.isdigit():
        return ["Podaj numer id faktury sprzedaży (liczbę), żeby pokazać jej pozycje."]
    try:
        tekst = polecenia.pozycje_wywozu_ue(
            kon.cfg, kon.conn, int(faktura), kontekst=kon.kontekst("vat-ue: pozycje faktury")
        )
    except NieprawidloweDaneError as blad:
        return [str(blad)]
    return tekst.splitlines()


@router.get(EKRAN.sciezka)
def vat_ue(request: Request, okres: str = "", faktura: str = "") -> Response:
    with otworz(request, EKRAN) as kon:
        napis = okres_z_napisu(okres, _poprzedni_miesiac(kon.teraz.date()))
        faktura_pozycje = faktura.strip()
        kontekst = {
            "okres": napis,
            "rodzaje": RODZAJE,
            "wpisy": _widok_wpisow(kon, napis),
            "lista_call_off": _widok_call_off(kon, napis),
            "faktura_pozycje": faktura_pozycje,
            "pozycje_wywozu": _pozycje_wywozu(kon, faktura_pozycje),
            "csrf": kon.csrf,
            "token_generuj": operacje.nowy_token(),
            "token_odnotuj": operacje.nowy_token(),
            "token_odnotuj_call_off": operacje.nowy_token(),
            "token_wnt": operacje.nowy_token(),
            "token_odliczenie": operacje.nowy_token(),
            "token_wycofaj_nabycie": operacje.nowy_token(),
            "token_wycofaj_dowod": operacje.nowy_token(),
            "token_import": operacje.nowy_token(),
            "token_dowod": operacje.nowy_token(),
            "token_stawka_krajowa": operacje.nowy_token(),
            "token_korekta": operacje.nowy_token(),
            "token_usun_nabycie": operacje.nowy_token(),
            "stawki_vat": stawki_vat_do_wyboru(kon.teraz.date()),
            "pojazd_udzial": rejestr_regul.procent_tekst(rejestr_regul.VAT_UDZIAL_POJAZDU_MIESZANEGO, kon.teraz.date()),
        }
        return strona_ekranu(request, kon, "vat_ue/vat_ue.html", kontekst)


@router.post(f"{EKRAN.sciezka}/generuj")
def generuj(
    request: Request, token_operacji: str = Form(""), okres: str = Form(""), rodzaj: str = Form("VAT-UE")
) -> Response:
    napis = okres_z_napisu(okres, "")

    def wykonaj(kon: KontekstEkranu) -> list[str]:
        wynik = polecenia.zapisz_vat_ue(
            kon.cfg, kon.conn, napis, rodzaj, kontekst=kon.kontekst("vat-ue: generowanie")
        )
        return polecenia.wydruk_kontrolny_vat_ue(wynik).splitlines()

    # Odmowa domeny (brak dowodu WDT, brak zmian, informacja już złożona) pada przed wierszem albo cofa transakcję,
    # więc token się zwalnia i poprawiony formularz z tym samym tokenem wytwarza plik. Padnięcie zapisu pliku po
    # commicie to `PlikWynikuError` (BazaError): wiersz już jest, więc flaga go nie zwalnia i token zostaje niepewny.
    return uruchom(
        request,
        EKRAN,
        operacja="vat_ue_generuj",
        tytul=f"{rodzaj} za {napis}",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=f"{EKRAN.sciezka}?okres={napis}",
        odmowa_zwalnia_token=True,
        skrot_danych=True,
        id_tokenu="tok-vat-ue-generuj",
    )


@router.post(f"{EKRAN.sciezka}/odnotuj")
def odnotuj(
    request: Request,
    token_operacji: str = Form(""),
    okres: str = Form(""),
    sha256: str = Form(""),
    zlozono: str = Form(""),
    identyfikator: str = Form(""),
) -> Response:
    napis = okres_z_napisu(okres, "")

    def wykonaj(kon: KontekstEkranu) -> list[str]:
        wpis_id = polecenia.odnotuj_zlozenie_vat_ue(
            kon.cfg,
            kon.conn,
            napis,
            sha256.strip(),
            zlozono.strip(),
            kontekst=kon.kontekst("vat-ue: odnotowanie złożenia"),
            identyfikator=identyfikator.strip() or None,
        )
        return [f"Odnotowano złożenie informacji za {napis} w rejestrze (wpis {wpis_id})."]

    # Odmowa (zły skrót, brak informacji) nie zostawia wpisu: wszystko idzie w transakcji, która się cofa.
    return uruchom(
        request,
        EKRAN,
        operacja="vat_ue_odnotuj",
        tytul=f"Złożenie informacji za {napis}",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=f"{EKRAN.sciezka}?okres={napis}",
        odmowa_zwalnia_token=True,
        skrot_danych=True,
    )


@router.post(f"{EKRAN.sciezka}/odnotuj-call-off")
def odnotuj_call_off(
    request: Request,
    token_operacji: str = Form(""),
    okres: str = Form(""),
    kod: str = Form(""),
    potwierdzam: str = Form(""),
) -> Response:
    napis = okres_z_napisu(okres, "")

    def wykonaj(kon: KontekstEkranu) -> list[str]:
        # Bez zaznaczonego potwierdzenia usługa nie dostaje kodu i odmawia, zanim cokolwiek zapisze.
        opisy = polecenia.odnotuj_korekte_call_off_vat_ue(
            kon.cfg,
            kon.conn,
            napis,
            kod=kod.strip() if potwierdzam == "tak" else "",
            kontekst=kon.kontekst("vat-ue: korekta call-off"),
        )
        return [f"Odnotowano korektę call-off za {napis}. Zmienione pozycje: {len(opisy)}.", *opisy]

    # Odmowa (brak potwierdzenia, brak złożonej informacji, lista zmieniona, brak zmian) nie zostawia wpisu: transakcja się cofa.
    return uruchom(
        request,
        EKRAN,
        operacja="vat_ue_odnotuj_call_off",
        tytul=f"Korekta call-off za {napis}",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=f"{EKRAN.sciezka}?okres={napis}",
        odmowa_zwalnia_token=True,
        skrot_danych=True,
    )


@router.post(f"{EKRAN.sciezka}/nabycie-wnt")
def nabycie_wnt(
    request: Request,
    token_operacji: str = Form(""),
    dowod: str = Form(""),
    dostawca: str = Form(""),
    kraj: str = Form(""),
    nr_vat: str = Form(""),
    data_dostawy: str = Form(""),
    data_wystawienia: str = Form(""),
    waluta: str = Form(""),
    kwota: str = Form(""),
    stawka: str = Form(""),
    odliczenie: str = Form(""),
    kurs: str = Form(""),
    tabela: str = Form(""),
    proporcja_szacunkowa: str = Form(""),
    srodek_trwaly: str = Form(""),
    potwierdzam_korekte_jpk: str = Form(""),
    data_zaplaty: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        wynik = polecenia.zapisz_wnt_ue(
            kon.cfg,
            kon.conn,
            dowod,
            dostawca,
            kraj,
            nr_vat,
            data_dostawy,
            data_wystawienia,
            waluta,
            kwota,
            stawka,
            kurs or None,
            tabela or None,
            odliczenie or None,
            srodek_trwaly=srodek_trwaly or None,
            kontekst=kon.kontekst("vat-ue: WNT"),
            proporcja_szacunkowa=proporcja_szacunkowa or None,
            potwierdzono_korekte_jpk=potwierdzam_korekte_jpk == "tak",
            data_zaplaty=data_zaplaty or None,
        )
        return [
            f"WNT zapisany w okresie {wynik.okres}: podstawa {wynik.netto_pln} zł, VAT {wynik.podatek_pln} zł, "
            f"{wynik.opis_odliczenia}. Id nabycia: {wynik.id}.{wynik.uwaga_jpk}"
        ]

    # Odmowa przed wpisem albo w wycofanej transakcji: nic nie zostaje, więc poprawiony formularz wraca z tym tokenem.
    return uruchom(
        request,
        EKRAN,
        operacja="vat_ue_wnt",
        tytul="Nabycie WNT z UE",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
        skrot_danych=True,
    )


@router.post(f"{EKRAN.sciezka}/nabycie-import")
def nabycie_import(
    request: Request,
    token_operacji: str = Form(""),
    dowod: str = Form(""),
    dostawca: str = Form(""),
    data_dopuszczenia: str = Form(""),
    kwota: str = Form(""),
    stawka: str = Form(""),
    odliczenie: str = Form(""),
    proporcja_szacunkowa: str = Form(""),
    srodek_trwaly: str = Form(""),
    potwierdzam_korekte_jpk: str = Form(""),
    data_zaplaty: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        wynik = polecenia.zapisz_import_ue(
            kon.cfg,
            kon.conn,
            dowod,
            dostawca,
            data_dopuszczenia,
            kwota,
            stawka,
            odliczenie or None,
            srodek_trwaly=srodek_trwaly or None,
            kontekst=kon.kontekst("vat-ue: import art. 33a"),
            proporcja_szacunkowa=proporcja_szacunkowa or None,
            potwierdzono_korekte_jpk=potwierdzam_korekte_jpk == "tak",
            data_zaplaty=data_zaplaty or None,
        )
        return [
            f"Import zapisany w okresie {wynik.okres}: podstawa {wynik.netto_pln} zł, VAT {wynik.podatek_pln} zł, "
            f"{wynik.opis_odliczenia}. Id nabycia: {wynik.id}.{wynik.uwaga_jpk}"
        ]

    # Odmowa przed wpisem albo w wycofanej transakcji: nic nie zostaje, więc poprawiony formularz wraca z tym tokenem.
    return uruchom(
        request,
        EKRAN,
        operacja="vat_ue_import",
        tytul="Import towarów (art. 33a)",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
        skrot_danych=True,
    )


@router.post(f"{EKRAN.sciezka}/stawka-krajowa")
def stawka_krajowa(
    request: Request,
    token_operacji: str = Form(""),
    faktura_id: str = Form(""),
    stawka: str = Form(""),
    stawki_pozycji: str = Form(""),
    cena: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        if not faktura_id.strip().isdigit():
            raise VatUeError(
                "Podaj numer id faktury sprzedaży (liczbę) przed zapisem stawki krajowej.",
                kod="vat_ue.faktura_id",
            )
        polecenia.zapisz_stawke_krajowa_ue(
            kon.cfg,
            kon.conn,
            int(faktura_id),
            stawka or None,
            cena=cena or None,
            stawki_pozycji=stawki_pozycji,
            kontekst=kon.kontekst("vat-ue: stawka krajowa"),
        )
        if stawki_pozycji.strip():
            return [f"Stawki krajowe zapisane dla pozycji faktury {faktura_id.strip()}."]
        return [f"Stawka krajowa {stawka} zapisana dla faktury {faktura_id.strip()}."]

    # Odmowa przed zapisem albo w wycofanej transakcji: nic nie zostaje, więc poprawiony formularz wraca z tym tokenem.
    return uruchom(
        request,
        EKRAN,
        operacja="vat_ue_stawka_krajowa",
        tytul="Stawka krajowa (dostawa wykazana po terminie dowodu)",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
        skrot_danych=True,
        ustawia_stan=True,
    )


@router.post(f"{EKRAN.sciezka}/nabycie-usun")
def nabycie_usun(
    request: Request,
    token_operacji: str = Form(""),
    nabycie_id: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        if not nabycie_id.strip().isdigit():
            raise VatUeError(
                "Podaj id nabycia (liczbę) z komunikatu odmowy przed usunięciem.",
                kod="vat_ue.nabycie_id",
            )
        okres = polecenia.usun_nabycie_ue(
            kon.cfg,
            kon.conn,
            int(nabycie_id),
            kontekst=kon.kontekst("vat-ue: usunięcie nabycia"),
        )
        return [f"Usunięto nabycie {nabycie_id.strip()} za {okres}; pełny wiersz jest w dzienniku."]

    # Odmowa przed usunięciem (złożona informacja albo JPK) nic nie zmienia, więc token wraca do poprawki.
    return uruchom(
        request,
        EKRAN,
        operacja="vat_ue_usun_nabycie",
        tytul="Usunięcie nabycia",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
        skrot_danych=True,
    )


@router.post(f"{EKRAN.sciezka}/nabycie-wycofaj")
def nabycie_wycofaj(
    request: Request,
    token_operacji: str = Form(""),
    nabycie_id: str = Form(""),
    uzasadnienie: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        if not nabycie_id.strip().isdigit():
            raise VatUeError(
                "Podaj id nabycia (liczbę) przed wycofaniem wpisu.",
                kod="vat_ue.nabycie_id",
            )
        return [
            polecenia.wycofaj_nabycie_ue(
                kon.cfg,
                kon.conn,
                int(nabycie_id),
                uzasadnienie,
                kontekst=kon.kontekst("vat-ue: wycofanie nabycia"),
            )
        ]

    # Odmowa (brak uzasadnienia, zły id) nic nie zmienia, więc token wraca do poprawki.
    return uruchom(
        request,
        EKRAN,
        operacja="vat_ue_wycofaj_nabycie",
        tytul="Wycofanie nabycia",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
        skrot_danych=True,
    )


@router.post(f"{EKRAN.sciezka}/dowod-wycofaj")
def dowod_wycofaj(
    request: Request,
    token_operacji: str = Form(""),
    faktura_id: str = Form(""),
    uzasadnienie: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        if not faktura_id.strip().isdigit():
            raise VatUeError(
                "Podaj id faktury sprzedaży (liczbę) przed wycofaniem dowodu wywozu.",
                kod="vat_ue.faktura_id",
            )
        return [
            polecenia.wycofaj_dowod_ue(
                kon.cfg,
                kon.conn,
                int(faktura_id),
                uzasadnienie,
                kontekst=kon.kontekst("vat-ue: wycofanie dowodu"),
            )
        ]

    return uruchom(
        request,
        EKRAN,
        operacja="vat_ue_wycofaj_dowod",
        tytul="Wycofanie dowodu wywozu",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
        skrot_danych=True,
    )


@router.post(f"{EKRAN.sciezka}/nabycie-odliczenie")
def nabycie_odliczenie(
    request: Request,
    token_operacji: str = Form(""),
    nabycie_id: str = Form(""),
    odliczenie: str = Form(""),
    proporcja_szacunkowa: str = Form(""),
    srodek_trwaly: str = Form(""),
    data_zaplaty: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        if not nabycie_id.strip().isdigit():
            raise VatUeError(
                "Podaj id nabycia (liczbę) z komunikatu odmowy przed zapisem prawa do odliczenia.",
                kod="vat_ue.nabycie_id",
            )
        uwaga = polecenia.ustaw_odliczenie_nabycia_ue(
            kon.cfg,
            kon.conn,
            int(nabycie_id),
            odliczenie or None,
            srodek_trwaly=srodek_trwaly or None,
            kontekst=kon.kontekst("vat-ue: prawo do odliczenia"),
            proporcja_szacunkowa=proporcja_szacunkowa or None,
            data_zaplaty=data_zaplaty or None,
        )
        return [f"Prawo do odliczenia zapisane dla nabycia {nabycie_id.strip()}.{uwaga}"]

    # Odmowa przed zmianą albo w wycofanej transakcji: nic nie zostaje, więc poprawiony formularz wraca z tym tokenem.
    return uruchom(
        request,
        EKRAN,
        operacja="vat_ue_odliczenie",
        tytul="Prawo do odliczenia nabycia",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
        skrot_danych=True,
        ustawia_stan=True,
    )


@router.post(f"{EKRAN.sciezka}/korekta-nabycia")
def korekta_nabycia(
    request: Request,
    token_operacji: str = Form(""),
    nabycie_id: str = Form(""),
    dowod: str = Form(""),
    data_wystawienia: str = Form(""),
    kwota: str = Form(""),
    przyczyna_od_wystawienia: str = Form(""),
    data_przyczyny: str = Form(""),
    potwierdzam_korekte_jpk: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        if not nabycie_id.strip().isdigit():
            raise VatUeError(
                "Podaj id nabycia pierwotnego (liczbę) przed zapisem korekty.",
                kod="vat_ue.nabycie_id",
            )
        wynik = polecenia.zapisz_korekte_nabycia_ue(
            kon.cfg,
            kon.conn,
            int(nabycie_id),
            dowod,
            data_wystawienia,
            kwota,
            przyczyna_od_wystawienia=przyczyna_od_wystawienia or None,
            data_przyczyny=data_przyczyny or None,
            potwierdzono_korekte_jpk=potwierdzam_korekte_jpk == "tak",
            kontekst=kon.kontekst("vat-ue: korekta nabycia"),
        )
        return [f"Korekta zapisana w okresie {wynik.okres} (wiersz id {wynik.id}).{wynik.uwaga_jpk}"]

    return uruchom(
        request,
        EKRAN,
        operacja="vat_ue_korekta_nabycia",
        tytul="Korekta nabycia z UE",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
        skrot_danych=True,
    )


@router.post(f"{EKRAN.sciezka}/dowod-wdt")
def dowod_wdt(
    request: Request,
    token_operacji: str = Form(""),
    faktura_id: str = Form(""),
    rodzaj: str = Form("WDT"),
    data_otrzymania: str = Form(""),
    dokument: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> list[str]:
        if not faktura_id.strip().isdigit():
            raise VatUeError(
                "Podaj numer id faktury sprzedaży (liczbę) przed zapisem dowodu wywozu.",
                kod="vat_ue.faktura_id",
            )
        _id_dowodu, zdanie = polecenia.zapisz_dowod_wdt_ue(
            kon.cfg,
            kon.conn,
            int(faktura_id),
            rodzaj,
            data_otrzymania,
            dokument,
            kontekst=kon.kontekst("vat-ue: dowód wywozu"),
        )
        wynik = [f"Dowód wywozu zapisany dla faktury {faktura_id.strip()}."]
        return wynik if zdanie is None else [*wynik, zdanie]

    # Odmowa przed wpisem albo w wycofanej transakcji: nic nie zostaje, więc poprawiony formularz wraca z tym tokenem.
    return uruchom(
        request,
        EKRAN,
        operacja="vat_ue_dowod",
        tytul="Dowód wywozu (stawka 0 %)",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
        skrot_danych=True,
    )
