"""Lista płac płatnika — odpowiednik `gui/screens/lista_plac.py`.

Odczyt: `polecenia.lista_list_plac_ze_stanem`, `polecenia.pozycje_listy_plac`,
`polecenia.wydruk_listy_plac` i `polecenia.lista_umow_placowych` (osoby do
wyboru przy pozycji). Czynności jak w oknie: utworzenie listy, dodanie
pozycji z datą rachunku, zatwierdzenie i zaksięgowanie. Strona niczego nie
liczy: kwoty pochodzą z usługi (wydruk i pozycje), a odmowy usługi wracają
jako komunikat. Wydruk na stronie to ten sam tekst co w oknie i w CLI.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi.place import (
    OPISY_PRZYCZYN_CHOROBY_LISTY,
    STATUS_ROBOCZY,
    STATUS_ZATWIERDZONA,
    STAN_NIE_MA_CZEGO_KSIEGOWAC,
    STAN_NIE_ZAKSIEGOWANA,
)
from eliczydlo.web import formaty, operacje
from eliczydlo.web.akcje import uruchom, uzupelnij
from eliczydlo.web.ekrany import Ekran, Kolumna, KontekstEkranu, otworz, strona_ekranu
from eliczydlo.web.strony import SZABLONY

router = APIRouter()
EKRAN = Ekran(klucz="lista_plac", sciezka="/lista-plac")

_RODZAJE = (
    ("umowa_o_prace", "Umowa o pracę"),
    ("umowa_zlecenia", "Umowa zlecenia"),
    ("powolanie", "Powołanie (członek zarządu)"),
)

KOLUMNY_LIST = (
    Kolumna("numer", "Numer"),
    Kolumna("miesiac", "Miesiąc należności"),
    Kolumna("wyplata", "Wypłata"),
    Kolumna("status", "Status"),
    Kolumna("zatwierdzono", "Zatwierdzono"),
    Kolumna("ksiegowanie", "Księgowanie"),
)
KOLUMNY_POZYCJI = (
    Kolumna("nr", "Nr"),
    Kolumna("osoba", "Osoba"),
    Kolumna("rodzaj", "Rodzaj"),
    Kolumna("kod", "Kod tytułu"),
    Kolumna("brutto", "Brutto"),
    Kolumna("zdrowotna", "Zdrowotna"),
    Kolumna("zaliczka", "Zaliczka"),
    Kolumna("netto", "Netto"),
    Kolumna("naleznosc", "Należność od uczestnika"),
    Kolumna("koszt", "Koszt pracodawcy"),
    Kolumna("rachunek", "Data rachunku"),
)


def _etykieta(wartosci: tuple[tuple[str, str], ...], klucz: str) -> str:
    return dict(wartosci).get(klucz, klucz)


def _id(tekst: str, nazwa: str) -> int:
    """Identyfikator z formularza; pusty albo cudzy napis to odmowa, nie zgadywanie."""
    if not tekst.strip().isdigit():
        raise ValueError(f"Pole „{nazwa}”: wybierz pozycję z listy.")
    return int(tekst)


def _odswiez_listy(lista_id: str) -> str:
    """Adres widoku po czynności na liście. Z numerem listy, bo bez niego widok pokazuje najnowszą listę
    (`listy[0]`, po id malejąco), a nie tę, na której użytkownik pracował."""
    lid = lista_id.strip()
    return f"{EKRAN.sciezka}?lista={lid}" if lid.isdigit() else EKRAN.sciezka


@router.get(EKRAN.sciezka)
def lista_plac(request: Request, lista: str = Query("")) -> Response:
    with otworz(request, EKRAN) as kon:
        pary = polecenia.lista_list_plac_ze_stanem(
            kon.cfg, kon.conn, kontekst=kon.kontekst("lista płac: listy")
        )
        listy = [lista for lista, _stan in pary]
        stany = {lista.id: stan for lista, stan in pary}
        umowy = polecenia.lista_umow_placowych(
            kon.cfg, kon.conn, kontekst=kon.kontekst("lista płac: umowy")
        )
        wybrana = next((l for l in listy if str(l.id) == lista.strip()), None)
        if wybrana is None and listy:
            wybrana = listy[0]
        pozycje = []
        wydruk = ""
        if wybrana is not None:
            pozycje = polecenia.pozycje_listy_plac(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("lista płac: pozycje"),
                lista_id=wybrana.id,
            )
            wydruk = polecenia.wydruk_listy_plac(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst("lista płac: wydruk"),
                lista_id=wybrana.id,
            )
        osoby = {u.id: u for u in umowy}
        wiersze_list = [
            {
                "numer": l.numer or str(l.id),
                "miesiac": l.miesiac_naleznosci,
                "wyplata": l.data_wyplaty.isoformat(),
                "status": "robocza" if l.status == STATUS_ROBOCZY else "zatwierdzona",
                "zatwierdzono": "—" if l.zatwierdzono_dnia is None else l.zatwierdzono_dnia.isoformat(),
                "ksiegowanie": stany[l.id],
                "id": str(l.id),
            }
            for l in listy
        ]
        wiersze_pozycji = []
        skladki_nieznane = any(p.skladki_fp_fgsp_nieznane for p in pozycje)
        for p in pozycje:
            u = osoby.get(p.umowa_id)
            wiersze_pozycji.append(
                {
                    "nr": str(p.id),
                    "osoba": f"{u.imie} {u.nazwisko}" if u is not None else f"umowa nr {p.umowa_id}",
                    "rodzaj": (
                        _etykieta(_RODZAJE, p.rodzaj_umowy)
                        if p.rodzaj_umowy is not None
                        else f"brak (wpisz), pozycja nr {p.id}"
                    ),
                    "kod": p.kod_tytulu or "—",
                    "brutto": formaty.kwota_do_przelewu(p.brutto),
                    "zdrowotna": formaty.kwota_do_przelewu(p.zdrowotna),
                    "zaliczka": formaty.kwota_do_przelewu(p.zaliczka),
                    "netto": formaty.kwota_do_przelewu(p.netto),
                    "naleznosc": formaty.kwota_do_przelewu(p.naleznosc_od_uczestnika),
                    "koszt": formaty.kwota_do_przelewu(p.koszt_pracodawcy),
                    "rachunek": "—" if p.data_rachunku is None else p.data_rachunku.isoformat(),
                }
            )
        robocza = wybrana is not None and wybrana.status == STATUS_ROBOCZY
        zatwierdzona = wybrana is not None and wybrana.status == STATUS_ZATWIERDZONA
        kafelki = (
            ("List płac", str(len(listy))),
            ("Roboczych", str(sum(1 for l in listy if l.status == STATUS_ROBOCZY))),
            ("Zatwierdzonych", str(sum(1 for l in listy if l.status == STATUS_ZATWIERDZONA))),
        )
        osoby_do_pozycji = [
            (str(u.id), f"{u.imie} {u.nazwisko} — {u.pesel_zamaskowany} — {_etykieta(_RODZAJE, u.rodzaj)}")
            for u in umowy
        ]
    return strona_ekranu(
        request,
        kon,
        "lista_plac/lista.html",
        {
            "kafelki": kafelki,
            "kolumny_list": KOLUMNY_LIST,
            "wiersze_list": wiersze_list,
            "wybrana": None if wybrana is None else {
                "id": str(wybrana.id),
                "numer": wybrana.numer or str(wybrana.id),
                "miesiac": wybrana.miesiac_naleznosci,
                "robocza": robocza,
                "zatwierdzona": zatwierdzona,
                "ksiegowanie": stany[wybrana.id],
                "moze_zaksiegowac": stany[wybrana.id] == STAN_NIE_ZAKSIEGOWANA,
                "nie_ma_czego_ksiegowac": stany[wybrana.id] == STAN_NIE_MA_CZEGO_KSIEGOWAC,
                "zaksiegowana": stany[wybrana.id] not in (STAN_NIE_ZAKSIEGOWANA, STAN_NIE_MA_CZEGO_KSIEGOWAC),
                "pusta": not pozycje,
            },
            "kolumny_pozycji": KOLUMNY_POZYCJI,
            "wiersze_pozycji": wiersze_pozycji,
            "skladki_nieznane": skladki_nieznane,
            "wydruk": wydruk,
            "osoby": osoby_do_pozycji,
            "przyczyny": OPISY_PRZYCZYN_CHOROBY_LISTY,
            "opcje_umowy_brak": not umowy,
            "token_utworz": operacje.nowy_token(),
            "token_pozycja": operacje.nowy_token(),
            "token_nieobecnosc": operacje.nowy_token(),
            "token_ewidencja": operacje.nowy_token(),
            "token_ekwiwalent": operacje.nowy_token(),
            "token_przelicz_fp": operacje.nowy_token(),
            "token_zatwierdz": operacje.nowy_token(),
            "token_usun": operacje.nowy_token(),
            "token_pozycja_usun": operacje.nowy_token(),
            "token_pozycja_rodzaj": operacje.nowy_token(),
            "token_pozycja_autorskie": operacje.nowy_token(),
            "token_pozycja_podstawa_chorobowa": operacje.nowy_token(),
            "token_przekazanie_ppk": operacje.nowy_token(),
            "token_zaksieguj": operacje.nowy_token(),
            "samochod_do_60kw": rejestr_regul.liczba_tekst(rejestr_regul.SAMOCHOD_PRYWATNY_DO_60KW, kon.teraz.date()),
            "samochod_powyzej_60kw": rejestr_regul.liczba_tekst(
                rejestr_regul.SAMOCHOD_PRYWATNY_POZOSTALE, kon.teraz.date()
            ),
            "choroba_dni": rejestr_regul.liczba_tekst(rejestr_regul.CHOROBOWE_LIMIT_DNI, kon.teraz.date()),
            "choroba_dni_po_50": rejestr_regul.liczba_tekst(rejestr_regul.CHOROBOWE_LIMIT_DNI_PO_50, kon.teraz.date()),
            "miesiecy_podstawy": rejestr_regul.liczba_tekst(rejestr_regul.ZASILEK_MIESIECY_PODSTAWY, kon.teraz.date()),
        },
    )


@router.post(f"{EKRAN.sciezka}/utworz")
def utworz_liste(
    request: Request,
    token_operacji: str = Form(""),
    miesiac: str = Form(""),
    data_wyplaty: str = Form(""),
    numer: str = Form(""),
    nieobecnosci: str = Form("brak"),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"miesiąc należności": miesiac, "data wypłaty": data_wyplaty})
        lista_id = polecenia.utworz_liste_plac(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst("strona: nowa lista płac"),
            miesiac_tekst=miesiac.strip(),
            data_wyplaty_tekst=data_wyplaty.strip(),
            numer_tekst=numer.strip(),
            nieobecnosci=nieobecnosci.strip(),
        )
        return f"Utworzono listę płac nr {lista_id}."

    return uruchom(
        request,
        EKRAN,
        operacja="lista_plac_utworz",
        tytul="Nowa lista płac",
        token=token_operacji,
        wykonaj=wykonaj,
        # Bez ?lista=: nowa lista ma najwyższe id, więc widok po odświeżeniu pokaże właśnie ją.
        odswiez=EKRAN.sciezka,
        skrot_danych=True,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/pozycja")
def dodaj_pozycje(
    request: Request,
    token_operacji: str = Form(""),
    lista_id: str = Form(""),
    umowa_id: str = Form(""),
    brutto: str = Form(""),
    data_rachunku: str = Form(""),
    godziny: str = Form(""),
    dni_przepracowane: str = Form(""),
    natura: str = Form(""),
    samochod: str = Form(""),
    samochod_dni: str = Form(""),
    samochod_odplatnosc: str = Form(""),
    autorskie: str = Form(""),
    potwierdz_naleznosc_ppk: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"umowa": umowa_id, "brutto": brutto})
        lid = _id(lista_id, "lista płac")
        wynik = polecenia.dodaj_pozycje_listy_plac(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: pozycja listy płac nr {lid}"),
            lista_id=lid,
            umowa_id=_id(umowa_id, "umowa"),
            brutto_tekst=brutto.strip(),
            data_rachunku_tekst=data_rachunku.strip() or None,
            godziny_tekst=godziny.strip() or None,
            dni_przepracowane_tekst=dni_przepracowane.strip() or None,
            natura_tekst=natura.strip(),
            samochod=samochod.strip() or None,
            samochod_dni_tekst=samochod_dni.strip(),
            samochod_odplatnosc_tekst=samochod_odplatnosc.strip(),
            autorskie_tekst=autorskie.strip(),
            potwierdz_naleznosc_ppk=potwierdz_naleznosc_ppk == "1",
        )
        return " ".join([f"Dodano pozycję do listy nr {lid}.", *wynik.uwagi])

    return uruchom(
        request,
        EKRAN,
        operacja="lista_plac_dodaj_pozycje",
        tytul="Pozycja listy płac",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=_odswiez_listy(lista_id),
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/nieobecnosc")
def dodaj_nieobecnosc(
    request: Request,
    token_operacji: str = Form(""),
    lista_id: str = Form(""),
    umowa_id: str = Form(""),
    okres_od: str = Form(""),
    okres_do: str = Form(""),
    przyczyna: str = Form(""),
    czas_pracy: str = Form(""),
    dni_u_innych: str = Form(""),
    podstawa_przejeta: str = Form(""),
) -> Response:
    """Wynagrodzenie za czas choroby na liście: ta sama funkcja co CLI `place lista nieobecnosc`. Kwotę i limit
    dni liczy usługa. Rodzaj stały, bo strona ma tylko chorobę; odmowa wraca jako komunikat."""

    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij(
            {
                "umowa": umowa_id,
                "od": okres_od,
                "do": okres_do,
                "przyczyna": przyczyna,
                "odpowiedzi o czas pracy": czas_pracy,
                "dni u innych płatników w roku": dni_u_innych,
            }
        )
        lid = _id(lista_id, "lista płac")
        wynik = polecenia.dodaj_nieobecnosc_listy_plac(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: nieobecność listy płac nr {lid}"),
            lista_id=lid,
            umowa_id=_id(umowa_id, "umowa"),
            rodzaj=polecenia.RODZAJ_NIEOBECNOSCI_CHOROBA,
            okres_od_tekst=okres_od.strip(),
            okres_do_tekst=okres_do.strip(),
            przyczyna=przyczyna.strip() or None,
            czas_pracy_tekst=czas_pracy.strip() or None,
            dni_u_innych_platnikow_tekst=dni_u_innych.strip(),
            podstawa_przejeta_tekst=podstawa_przejeta.strip() or None,
        )
        tekst = f"Dopisano nieobecność nr {wynik.id} do listy nr {lid}: płatnik płaci {wynik.dni_platnika} dni."
        if wynik.dni_zasilku:
            tekst += f" Pozostałe {wynik.dni_zasilku} dni idą na zasiłek ZUS (art. 92 § 4 Kodeksu pracy)."
        tekst += " Brutto obejmuje wynagrodzenie chorobowe wpisane na tej liście."
        return tekst

    return uruchom(
        request,
        EKRAN,
        operacja="lista_plac_nieobecnosc",
        tytul="Nieobecność na liście płac",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=_odswiez_listy(lista_id),
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/ewidencja")
def zapisz_ewidencje(
    request: Request,
    token_operacji: str = Form(""),
    lista_id: str = Form(""),
    umowa_id: str = Form(""),
    godziny_przepracowane: str = Form(""),
    godziny_wymiaru: str = Form(""),
) -> Response:
    """Ewidencja czasu pracy za miesiąc listy: ta sama funkcja co CLI `place lista ewidencja`."""

    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"umowa": umowa_id, "godziny przepracowane": godziny_przepracowane, "wymiar godzin": godziny_wymiaru})
        lid = _id(lista_id, "lista płac")
        nowy_id = polecenia.zapisz_ewidencje_czasu_pracy_listy(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: ewidencja czasu pracy listy płac nr {lid}"),
            lista_id=lid,
            umowa_id=_id(umowa_id, "umowa"),
            godziny_przepracowane_tekst=godziny_przepracowane.strip(),
            godziny_wymiaru_tekst=godziny_wymiaru.strip(),
        )
        return f"Zapisano ewidencję czasu pracy nr {nowy_id} na liście nr {lid}."

    return uruchom(
        request,
        EKRAN,
        operacja="lista_plac_ewidencja",
        tytul="Ewidencja czasu pracy na liście płac",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=_odswiez_listy(lista_id),
        odmowa_zwalnia_token=True,
        ustawia_stan=True,
    )


@router.post(f"{EKRAN.sciezka}/ekwiwalent")
def zapisz_ekwiwalent(
    request: Request,
    token_operacji: str = Form(""),
    lista_id: str = Form(""),
    umowa_id: str = Form(""),
    godziny: str = Form(""),
    podstawa_miesieczna: str = Form(""),
) -> Response:
    """Ekwiwalent za niewykorzystany urlop na liście: ta sama funkcja co CLI `place lista ekwiwalent`."""

    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"umowa": umowa_id, "godziny urlopu": godziny, "miesięczna podstawa": podstawa_miesieczna})
        lid = _id(lista_id, "lista płac")
        wynik = polecenia.zapisz_ekwiwalent_urlopu_listy(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: ekwiwalent za urlop na liście płac nr {lid}"),
            lista_id=lid,
            umowa_id=_id(umowa_id, "umowa"),
            godziny_tekst=godziny.strip(),
            podstawa_miesieczna_tekst=podstawa_miesieczna.strip(),
        )
        return f"Zapisano ekwiwalent nr {wynik.id} na liście nr {lid}: {wynik.godziny} godz."

    return uruchom(
        request,
        EKRAN,
        operacja="lista_plac_ekwiwalent",
        tytul="Ekwiwalent za urlop na liście płac",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=_odswiez_listy(lista_id),
        odmowa_zwalnia_token=True,
        ustawia_stan=True,
    )


@router.post(f"{EKRAN.sciezka}/przelicz-fp-fgsp")
def przelicz_fp_fgsp(request: Request, token_operacji: str = Form(""), lista_id: str = Form("")) -> Response:
    """Dopisuje FP, FS i FGŚP pozycjom bez stawki z ustawy budżetowej: ta sama funkcja co CLI `place lista przelicz-fp-fgsp`."""

    def wykonaj(kon: KontekstEkranu) -> str:
        lid = _id(lista_id, "lista płac")
        liczba = polecenia.przelicz_fp_fgsp_listy(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: przeliczenie FP i FGŚP listy płac nr {lid}"),
            lista_id=lid,
        )
        return f"Dopisano składki FP, FS i FGŚP {liczba} pozycjom listy płac nr {lid}."

    return uruchom(
        request,
        EKRAN,
        operacja="lista_plac_przelicz_fp_fgsp",
        tytul="Przeliczenie FP i FGŚP listy płac",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=_odswiez_listy(lista_id),
        odmowa_zwalnia_token=True,
        ustawia_stan=True,
    )


@router.post(f"{EKRAN.sciezka}/przekazanie-ppk")
def przekazanie_ppk_listy(
    request: Request,
    token_operacji: str = Form(""),
    lista_id: str = Form(""),
    data_przekazania: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        lid = _id(lista_id, "lista płac")
        polecenia.ustaw_przekazanie_ppk_listy(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: przekazanie PPK listy płac nr {lid}"),
            lista_id=lid,
            data_tekst=data_przekazania,
        )
        return f"Zapisano przekazanie PPK listy płac nr {lid}: {data_przekazania.strip()}."

    return uruchom(
        request,
        EKRAN,
        operacja="lista_plac_przekazanie_ppk",
        tytul="Przekazanie wpłat PPK",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=_odswiez_listy(lista_id),
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/zatwierdz")
def zatwierdz_liste(
    request: Request,
    token_operacji: str = Form(""),
    lista_id: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        lid = _id(lista_id, "lista płac")
        wynik = polecenia.zatwierdz_liste_plac(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: zatwierdzenie listy płac nr {lid}"),
            lista_id=lid,
        )
        return " ".join([f"Zatwierdzono listę płac nr {lid}.", *wynik.uwagi])

    return uruchom(
        request,
        EKRAN,
        operacja="lista_plac_zatwierdz",
        tytul="Zatwierdzenie listy płac",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=_odswiez_listy(lista_id),
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/usun")
def usun_liste(
    request: Request,
    token_operacji: str = Form(""),
    lista_id: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        lid = _id(lista_id, "lista płac")
        wynik = polecenia.usun_liste_plac(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: usunięcie roboczej listy płac nr {lid}"),
            lista_id=lid,
        )
        return " ".join([f"Usunięto roboczą listę płac nr {lid}.", *wynik.uwagi])

    return uruchom(
        request,
        EKRAN,
        operacja="lista_plac_usun",
        tytul="Usunięcie roboczej listy płac",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/pozycja-usun")
def usun_pozycje(
    request: Request,
    token_operacji: str = Form(""),
    pozycja_id: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        pid = _id(pozycja_id, "pozycja listy płac")
        wynik = polecenia.usun_pozycje_listy_plac(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: usunięcie pozycji listy płac nr {pid}"),
            pozycja_id=pid,
        )
        return " ".join([f"Usunięto pozycję listy płac nr {pid}.", *wynik.uwagi])

    return uruchom(
        request,
        EKRAN,
        operacja="lista_plac_pozycja_usun",
        tytul="Usunięcie pozycji listy płac",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/pozycja-rodzaj")
def ustaw_rodzaj_pozycji(
    request: Request,
    token_operacji: str = Form(""),
    pozycja_id: str = Form(""),
    rodzaj: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        pid = _id(pozycja_id, "pozycja listy płac")
        uzupelnij({"rodzaj umowy": rodzaj})
        polecenia.ustaw_rodzaj_pozycji_listy_plac(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: rodzaj umowy pozycji listy płac nr {pid}"),
            pozycja_id=pid,
            rodzaj=rodzaj,
        )
        return f"Wpisano rodzaj umowy pozycji listy płac nr {pid}."

    return uruchom(
        request,
        EKRAN,
        operacja="lista_plac_pozycja_rodzaj",
        tytul="Rodzaj umowy pozycji listy płac",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/pozycja-autorskie")
def ustaw_autorskie_pozycji(
    request: Request,
    token_operacji: str = Form(""),
    pozycja_id: str = Form(""),
    kwota: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        pid = _id(pozycja_id, "pozycja listy płac")
        uzupelnij({"brutto z praw autorskich": kwota})
        polecenia.ustaw_autorskie_pozycji_listy_plac(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: brutto z praw autorskich pozycji listy płac nr {pid}"),
            pozycja_id=pid,
            kwota_tekst=kwota,
        )
        return f"Wpisano brutto z praw autorskich pozycji listy płac nr {pid}: {kwota.strip()} zł."

    # Wynik niesie kwotę, więc przeprowadzenie strony byłoby jego utratą: wynik zostaje przy formularzu (`skrot_danych`).
    return uruchom(
        request,
        EKRAN,
        operacja="lista_plac_pozycja_autorskie",
        tytul="Brutto z praw autorskich pozycji listy płac",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        skrot_danych=True,
        odmowa_zwalnia_token=True,
        ustawia_stan=True,
    )


@router.post(f"{EKRAN.sciezka}/pozycja-podstawa-chorobowa")
def ustaw_podstawe_chorobowej_pozycji(
    request: Request,
    token_operacji: str = Form(""),
    pozycja_id: str = Form(""),
    podstawa: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        pid = _id(pozycja_id, "pozycja listy płac")
        uzupelnij({"podstawa chorobowa": podstawa})
        polecenia.ustaw_podstawe_chorobowej_pozycji(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: podstawa chorobowa pozycji listy płac nr {pid}"),
            pozycja_id=pid,
            podstawa_tekst=podstawa,
        )
        return f"Wpisano podstawę chorobową pozycji listy płac nr {pid}."

    return uruchom(
        request,
        EKRAN,
        operacja="lista_plac_pozycja_podstawa_chorobowa",
        tytul="Podstawa chorobowa pozycji listy płac",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/zaksieguj")
def zaksieguj_liste(
    request: Request,
    token_operacji: str = Form(""),
    lista_id: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        lid = _id(lista_id, "lista płac")
        polecenia.zaksieguj_liste_plac(
            kon.cfg,
            kon.conn,
            kontekst=kon.kontekst(f"strona: zaksięgowanie listy płac nr {lid}"),
            lista_id=lid,
        )
        return f"Zaksięgowano listę płac nr {lid}."

    return uruchom(
        request,
        EKRAN,
        operacja="lista_plac_zaksieguj",
        tytul="Zaksięgowanie listy płac",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=_odswiez_listy(lista_id),
        odmowa_zwalnia_token=True,
    )


def _podglad_przeliczenia(kon: KontekstEkranu, lista_id: int) -> dict[str, Any]:
    """Plan przeliczenia z usługi: tekst, kod i czy są zmiany. Podgląd niczego nie zapisuje."""
    plan = polecenia.przelicz_liste_plac(
        kon.cfg,
        kon.conn,
        kontekst=kon.kontekst(f"strona: podgląd przeliczenia listy płac nr {lista_id}"),
        lista_id=lista_id,
    )
    return {"lista_id": plan.lista_id, "tekst": plan.tekst, "kod": plan.kod, "zmiany": bool(plan.zmiany)}


def _fragment_przeliczenia(
    request: Request,
    kon: KontekstEkranu,
    *,
    blad: str = "",
    linie: list[str] | None = None,
    ostrzezenia: list[str] | None = None,
    blad_podgladu: str = "",
    podglad: dict[str, Any] | None = None,
    odswiez: str = "",
    powtorka: bool = False,
    status: int = 200,
) -> Response:
    return SZABLONY.TemplateResponse(
        request,
        "lista_plac/_przeliczenie.html",
        {
            "csrf": kon.csrf,
            "token": operacje.nowy_token(),
            "blad": blad,
            "blad_podgladu": blad_podgladu,
            "linie": linie or [],
            "ostrzezenia": ostrzezenia or [],
            "podglad": podglad,
            "odswiez": odswiez,
            "powtorka": powtorka,
        },
        status_code=status,
    )


@router.post(f"{EKRAN.sciezka}/przelicz")
def podglad_przeliczenia(request: Request, lista_id: str = Form("")) -> Response:
    """Podgląd z karty roboczej listy. Liczy się po kliknięciu, a nie przy każdym otwarciu karty."""
    with otworz(request, EKRAN) as kon:
        wynik = operacje.wykonaj_bez_tokenu(
            "lista_plac_przelicz_podglad",
            lambda: _podglad_przeliczenia(kon, _id(lista_id, "lista płac")),
        )
        if "blad" in wynik:
            return _fragment_przeliczenia(request, kon, blad=wynik["blad"])
        return _fragment_przeliczenia(request, kon, podglad=wynik)


@router.post(f"{EKRAN.sciezka}/przelicz/zatwierdz")
def zatwierdz_przeliczenie(
    request: Request,
    token_operacji: str = Form(""),
    lista_id: str = Form(""),
    kod: str = Form(""),
) -> Response:
    """Zatwierdzenie podglądu, jednorazowo na token. Odmowa (także nieaktualny kod) nic nie zapisuje, więc odpowiedź
    to 409 ze świeżym planem, z którego wolno zatwierdzić ponownie. Wynik z ostrzeżeniami nie przeładowuje strony."""
    with otworz(request, EKRAN) as kon:

        def zrob() -> dict[str, Any]:
            lid = _id(lista_id, "lista płac")
            zapis = polecenia.zatwierdz_przeliczenie_listy_plac(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: zatwierdzenie przeliczenia listy płac nr {lid}"),
                lista_id=lid,
                kod=kod,
            )
            return {"linie": list(zapis.linie()), "ostrzezenia": list(zapis.uwagi)}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "lista_plac_przelicz_zatwierdz",
            token_operacji,
            zrob,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        if "blad" in wynik:
            podglad: dict[str, Any] | None = None
            blad_podgladu = ""
            # Po odmowie ze starym kodem karta pokazuje świeży plan. W trakcie albo po niepewnym zapisie planu nie pokazuje.
            if stan != "w_toku" and not wynik.get("niepewny"):
                swiezy = operacje.wykonaj_bez_tokenu(
                    "lista_plac_przelicz_podglad",
                    lambda: _podglad_przeliczenia(kon, _id(lista_id, "lista płac")),
                )
                if "blad" in swiezy:
                    blad_podgladu = swiezy["blad"]
                else:
                    podglad = swiezy
            return _fragment_przeliczenia(
                request, kon, blad=wynik["blad"], blad_podgladu=blad_podgladu, podglad=podglad, status=409
            )
        # Bez odsyłacza przy powtórce i ostrzeżeniach widok nie odświeża się sam: numery pozycji na tabeli są stare.
        bez_odswiezenia = stan == "powtorka" or bool(wynik.get("ostrzezenia"))
        odpowiedz = _fragment_przeliczenia(
            request,
            kon,
            linie=wynik.get("linie", []),
            ostrzezenia=wynik.get("ostrzezenia", []),
            odswiez=_odswiez_listy(lista_id) if bez_odswiezenia else "",
            powtorka=stan == "powtorka",
        )
        if not bez_odswiezenia:
            odpowiedz.headers["HX-Refresh"] = "true"
        return odpowiedz
