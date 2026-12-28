"""Ekran „Czynności cywilnoprawne (PCC)” na stronie: zakup rzeczy ruchomych od osoby prywatnej
i pożyczka zaciągnięta przez JDG albo spółkę cywilną, z podatkiem i terminem zapłaty. Odpowiednik
`gui/screens/czynnosci_cywilnoprawne.py`.

Podatek i termin liczy usługa `uslugi.czynnosci_cywilnoprawne`, ta sama co okno i CLI. Odmowę
(brak danej, pożyczka od osoby z I grupy, wspólnik w JDG, zła kwota) wydaje ta sama usługa.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.klienci import polecenia
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import czynnosci_cywilnoprawne as uslugi_czynnosci
from eliczydlo.web import formaty, operacje
from eliczydlo.web.akcje import Wynik, uruchom
from eliczydlo.web.ekrany import Ekran, KontekstEkranu, otworz, sprawdz_potwierdzenie, strona_ekranu
from eliczydlo.web.komponenty import numer_z_formularza

router = APIRouter()
EKRAN = Ekran(klucz="czynnosci_cywilnoprawne", sciezka="/czynnosci-cywilnoprawne")


@router.get(EKRAN.sciezka)
def czynnosci_cywilnoprawne(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        czynnosci = polecenia.stan_czynnosci_cywilnoprawnych(
            kon.cfg, kon.conn, kontekst=kon.kontekst("strona: czynności cywilnoprawne")
        )
        widok = {
            "rodzaje": list(uslugi_czynnosci.RODZAJE.items()),
            "pozyczkodawcy": list(uslugi_czynnosci.pozyczkodawcy_dla(kon.cfg).items()),
            "czynnosci": [
                {
                    "id": czynnosc.id,
                    "data": f"{czynnosc.data:%d.%m.%Y}",
                    "rodzaj": uslugi_czynnosci.nazwa_czynnosci(czynnosc),
                    "wartosc": formaty.kwota(czynnosc.wartosc),
                    "podatek": f"{czynnosc.podatek_zl} zł" if czynnosc.termin else "brak do zapłaty",
                    "termin": f"{czynnosc.termin:%d.%m.%Y}" if czynnosc.termin else "",
                    "zaplacono": f"{czynnosc.zaplacono:%d.%m.%Y}" if czynnosc.zaplacono else "",
                }
                for czynnosc in czynnosci
            ],
            "token_zapisu": operacje.nowy_token(),
            "token_wycofania": operacje.nowy_token(),
            "token_zaplaty": operacje.nowy_token(),
            "termin_pcc_dni": rejestr_regul.liczba_tekst(rejestr_regul.PCC_ZGLOSZENIE_TERMIN_DNI, kon.teraz.date()),
        }
    return strona_ekranu(request, kon, "czynnosci_cywilnoprawne/strona.html", widok)


@router.post("/czynnosci-cywilnoprawne/zapisz")
def zapisz(
    request: Request,
    token_operacji: str = Form(""),
    rodzaj: str = Form(""),
    data: str = Form(""),
    wartosc: str = Form(""),
    pozyczkodawca: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        try:
            data_czynnosci = date.fromisoformat(data.strip())
        except ValueError as blad:
            raise NieprawidloweDaneError(
                "Data musi mieć postać RRRR-MM-DD.", kod="czynnosc.nieprawidlowa_data"
            ) from blad
        czynnosc = polecenia.zapisz_czynnosc_cywilnoprawna(
            kon.cfg,
            kon.conn,
            rodzaj=rodzaj.strip(),
            data=data_czynnosci,
            wartosc=wartosc,
            pozyczkodawca=pozyczkodawca.strip() or None,
            kontekst=kon.kontekst(f"strona: czynność cywilnoprawna {rodzaj.strip()}"),
        )
        nazwa = uslugi_czynnosci.nazwa_czynnosci(czynnosc)
        if czynnosc.termin is None:
            zdania = [f"Zapisano: {nazwa}, PCC brak do zapłaty."]
        else:
            zdania = [f"Zapisano: {nazwa}, PCC {czynnosc.podatek_zl} zł, zapłata do {czynnosc.termin:%d.%m.%Y}."]
        ostrzezenie = uslugi_czynnosci.ostrzezenie_po_terminie(czynnosc, uslugi_czynnosci.dzisiaj())
        if ostrzezenie is not None:
            zdania.append(ostrzezenie)
        return Wynik(tuple(zdania))

    return uruchom(
        request,
        EKRAN,
        operacja="czynnosc_cywilnoprawna_zapisz",
        tytul="Czynności cywilnoprawne",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        # Odmowa przed zapisem (zla data, wartosc) zwalnia token; formularz zostaje przy tym samym tokenie.
        odmowa_zwalnia_token=True,
        skrot_danych=True,
    )


@router.post("/czynnosci-cywilnoprawne/wycofaj")
def wycofaj(
    request: Request,
    token_operacji: str = Form(""),
    czynnosc_id: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    """Wycofanie błędnie wpisanej czynności: ta sama usługa co `czynnosci-cywilnoprawne wycofaj` i okno.
    Frazę `WYCOFAJ CZYNNOSC <nr>` buduje trasa. Odmowa przed zapisem zwalnia token, więc poprawione
    potwierdzenie idzie tym samym tokenem."""
    nr = numer_z_formularza(czynnosc_id, "Numer czynności")
    sprawdz_potwierdzenie(potwierdzenie, f"WYCOFAJ CZYNNOSC {nr}")

    def wykonaj(kon: KontekstEkranu) -> Wynik:
        usunieta = polecenia.wycofaj_czynnosc_cywilnoprawna(
            kon.cfg,
            kon.conn,
            czynnosc_id=nr,
            kontekst=kon.kontekst("strona: wycofanie czynności cywilnoprawnej"),
        )
        return Wynik(
            (
                f"Wycofano: {uslugi_czynnosci.nazwa_czynnosci(usunieta)} z {usunieta.data:%d.%m.%Y}. "
                "Ślad zostaje w dzienniku zdarzeń.",
            )
        )

    return uruchom(
        request,
        EKRAN,
        operacja="czynnosc_cywilnoprawna_wycofaj",
        tytul="Czynności cywilnoprawne",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
        skrot_danych=True,
    )


@router.post("/czynnosci-cywilnoprawne/zaplacone")
def zaplacone(
    request: Request,
    token_operacji: str = Form(""),
    czynnosc_id: str = Form(""),
    data: str = Form(""),
) -> Response:
    """Zapis dnia zapłaty PCC od czynności: ta sama usługa co okno i `czynnosci-cywilnoprawne zaplacone`."""
    nr = numer_z_formularza(czynnosc_id, "Numer czynności")

    def wykonaj(kon: KontekstEkranu) -> Wynik:
        try:
            data_zaplaty = date.fromisoformat(data.strip())
        except ValueError as blad:
            raise NieprawidloweDaneError(
                "Data zapłaty musi mieć postać RRRR-MM-DD.", kod="czynnosc.nieprawidlowa_data"
            ) from blad
        czynnosc = polecenia.oznacz_zaplacone_czynnosc_cywilnoprawna(
            kon.cfg,
            kon.conn,
            czynnosc_id=nr,
            data=data_zaplaty,
            kontekst=kon.kontekst("strona: zapłata PCC od czynności cywilnoprawnej"),
        )
        return Wynik(
            (
                f"Zapisano zapłatę PCC {czynnosc.zaplacono:%d.%m.%Y} za {uslugi_czynnosci.nazwa_czynnosci(czynnosc)} "
                f"z {czynnosc.data:%d.%m.%Y}.",
            )
        )

    return uruchom(
        request,
        EKRAN,
        operacja="czynnosc_cywilnoprawna_zaplacone",
        tytul="Czynności cywilnoprawne",
        odmowa_zwalnia_token=True,
        skrot_danych=True,
        ustawia_stan=True,
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
    )
