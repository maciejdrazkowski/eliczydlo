"""Usługa danych firmy: dane, karta firmy, zgłoszenie zmiany danych, zmiana danych firmy i urzędu.

Odczyty nic nie zapisują. Zapisy otwierają transakcję, zapisują przez usługi ustawień i oświadczeń
albo przez `silnik.baza`, a w tej samej transakcji dopisują wpis do dziennika.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.rdzen import baza_firma, usluga_kody, usluga_osoby, usluga_regon, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_firma import (
    AdresFirmy,
    DaneFirmy,
    DaneZmiany,
    DanePodatnika,
    KartaFirmy,
    KodPkd,
    OknoProfilu,
    PkdFirmy,
    PokazFirme,
    ProfilVat,
    RodzajProfilu,
    SladZmiany,
    SprawdzZmiane,
    StatusRejestracji,
    Czestotliwosc,
    TrybZaliczekPit,
    UrzadFirmy,
    WynikZmiany,
    WynikZmianyFirmy,
    ZapisanaZmiana,
    ZmianaDanych,
    ZmienFirme,
    ZmienionyProfil,
    ZmienUrzad,
)
from eliczydlo.moduly.rdzen.dane_kody import WykazUrzedow
from eliczydlo.moduly.rdzen.dane_osoby import DaneOsoby, Rola
from eliczydlo.moduly.rdzen.dane_regon import RodzajRegon, SprawdzRegon
from eliczydlo.moduly.rdzen.reguly_firma import OD as OD_ZMIAN
from eliczydlo.moduly.rdzen.reguly_firma import ZGLOSZENIE_ZMIANY
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.okno import na_dzien, zmien_od
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.brak_profilu_vat",
    "rdzen.firma_bez_zmian",
    "rdzen.krs_bledny",
    "rdzen.krs_nie_dotyczy",
    "rdzen.pkd_bledny",
    "rdzen.pkd_brak_glownego",
    "rdzen.pkd_powtorzony",
)

KLUCZ_NAZWY = "firma.nazwa"
KLUCZ_EMAILU = "firma.email"
KLUCZ_TELEFONU = "firma.telefon"
KLUCZ_ADRESU = "firma.adres"
KLUCZ_PKD = "firma.pkd"

RODZAJ_OSWIADCZENIA_ZMIANY = "rdzen.zmiana_firmy"

# Terminy, które liczy zgłoszenie zmiany. Zmiana bez terminu nie ma żadnego z nich.
_KLUCZE_TERMINOW = ("rdzen.termin_zmiany_ceidg", "rdzen.termin_aktualizacji_nip", "ksiegi.termin_wniosku_krs")

# Ustawy nie mają przesunięcia z soboty na poniedziałek, więc program pokazuje dzień ustawowy bez korekty.
_UWAGA_PRZESUNIECIA = "Nie znaleziono przesunięcia z soboty na poniedziałek, więc termin jest dniem wcześniejszym."
_UWAGA_REGON_KRS = "REGON i KRS nie mają daty: zapisano je w podmiocie bez oświadczenia zmiany."
_ZMIANA_SPRZED_REGULY = "Terminu dla tak dawnej zmiany program nie liczy."

# Kody wpisywane w formularzu: wzór NN.NN.L i KRS z dziesięciu cyfr. Cyfry ASCII, bo tak przyjmuje rejestr.
_WZOR_PKD = re.compile(r"[0-9]{2}\.[0-9]{2}\.[A-Z]")
_WZOR_KRS = re.compile(r"[0-9]{10}")

_NAZWY_FORMY = {
    "JDG": "Jednoosobowa działalność gospodarcza",
    "SPOLKA_CYWILNA": "Spółka cywilna",
    "SPOLKA_ZOO": "Spółka z ograniczoną odpowiedzialnością",
}
_NAZWY_VAT = {
    "czynny": "Czynny podatnik VAT",
    "zwolniony": "Zwolniony z VAT",
    "niezarejestrowany": "Niezarejestrowany w VAT",
}
_NAZWY_PIT = {"SKALA": "Skala podatkowa", "LINIOWY": "Podatek liniowy", "RYCZALT": "Ryczałt ewidencjonowany"}
_NAZWY_CIT = {
    "maly": "Mały podatnik CIT",
    "rozpoczynajacy": "Podatnik rozpoczynający działalność",
    "pozostaly": "Pozostały podatnik CIT",
    "ryczalt": "Ryczałt od dochodów spółek",
}
_TRYB_ZALICZEK = {
    "miesieczne": TrybZaliczekPit.MIESIECZNE,
    "kwartalne": TrybZaliczekPit.KWARTALNE,
    "uproszczone": TrybZaliczekPit.UPROSZCZONE,
}
_STATUS_VAT = {
    "czynny": StatusRejestracji.CZYNNY,
    "zwolniony": StatusRejestracji.ZWOLNIONY,
    "niezarejestrowany": StatusRejestracji.NIEZAREJESTROWANY,
}
_CZESTOTLIWOSC_VAT = {"miesieczna": Czestotliwosc.MIESIECZNA, "kwartalna": Czestotliwosc.KWARTALNA}


@dataclass(frozen=True, slots=True)
class _RegonKrs:
    """Wartości wiersza podmiotu przed zmianą i po niej, zapisywane w dzienniku."""

    regon: str | None
    krs: str | None


def _data(dzien: date) -> str:
    return f"{dzien:%d.%m.%Y}"


def _tekst(wartosc: str | None) -> str | None:
    # Pusty napis w ustawieniu znaczy „nie podano”, więc odczyt oddaje None.
    if wartosc is None:
        return None
    czysty = wartosc.strip()
    return czysty or None


def _wymagany(wartosc: str, pole: str) -> str:
    czysty = wartosc.strip()
    if not czysty:
        raise Odmowa("rdzen.pusta_wartosc", "Wpisz wartość.", "Uzupełnij pole.", pole=pole)
    return czysty


def _data_albo_brak(tekst: str | None) -> date | None:
    return None if tekst is None else date.fromisoformat(tekst)


def _ustawienie(k: Kontekst, klucz: str, dzien: date) -> str | None:
    return _tekst(usluga_zapisy.ustawienie_na(k, klucz, dzien))


def _nazwa(k: Kontekst, dzien: date) -> str:
    nazwa = _ustawienie(k, KLUCZ_NAZWY, dzien)
    if nazwa is None:
        raise ValueError("Firma bez nazwy to błąd programu: nazwę zapisuje zakładanie firmy.")
    return nazwa


def _wymagany_klucz(dane: dict[str, str | None], klucz: str) -> str:
    wartosc = dane.get(klucz)
    if wartosc is None:
        raise ValueError(f"Adres firmy bez pola {klucz} to błąd danych.")
    return wartosc


def _adres_do_json(adres: AdresFirmy | None) -> str:
    if adres is None:
        return ""
    dane: dict[str, str | None] = {
        "kraj": adres.kraj,
        "wojewodztwo": adres.wojewodztwo,
        "powiat": adres.powiat,
        "gmina": adres.gmina,
        "miejscowosc": adres.miejscowosc,
        "ulica": adres.ulica,
        "nr_domu": adres.nr_domu,
        "nr_lokalu": adres.nr_lokalu,
        "kod_pocztowy": adres.kod_pocztowy,
    }
    return json.dumps(dane, ensure_ascii=False, sort_keys=True)


def _adres_z_json(tekst: str | None) -> AdresFirmy | None:
    if tekst is None:
        return None
    dane: dict[str, str | None] = json.loads(tekst)
    return AdresFirmy(
        kraj=_wymagany_klucz(dane, "kraj"),
        wojewodztwo=dane.get("wojewodztwo"),
        powiat=dane.get("powiat"),
        gmina=dane.get("gmina"),
        miejscowosc=_wymagany_klucz(dane, "miejscowosc"),
        ulica=dane.get("ulica"),
        nr_domu=_wymagany_klucz(dane, "nr_domu"),
        nr_lokalu=dane.get("nr_lokalu"),
        kod_pocztowy=_wymagany_klucz(dane, "kod_pocztowy"),
    )


def _adres(k: Kontekst, dzien: date) -> AdresFirmy | None:
    return _adres_z_json(_ustawienie(k, KLUCZ_ADRESU, dzien))


def _pkd_do_json(pkd: PkdFirmy | None) -> str:
    if pkd is None:
        return ""
    return json.dumps({"glowny": pkd.glowny, "pozostale": list(pkd.pozostale)}, ensure_ascii=False, sort_keys=True)


def _pkd_z_json(tekst: str | None) -> PkdFirmy | None:
    if tekst is None:
        return None
    dane: dict[str, object] = json.loads(tekst)
    glowny = dane.get("glowny")
    pozostale = dane.get("pozostale")
    if not isinstance(glowny, str) or not isinstance(pozostale, list):
        raise ValueError("Ustawienie PKD firmy ma zły kształt to błąd danych.")
    if not all(isinstance(kod, str) for kod in pozostale):
        raise ValueError("Ustawienie PKD firmy ma zły kształt to błąd danych.")
    return PkdFirmy(glowny=glowny, pozostale=tuple(str(kod) for kod in pozostale))


def _pkd(k: Kontekst, dzien: date) -> PkdFirmy | None:
    return _pkd_z_json(_ustawienie(k, KLUCZ_PKD, dzien))


def _kontakt_do_json(email: str | None, telefon: str | None) -> str:
    return json.dumps({"email": email, "telefon": telefon}, ensure_ascii=False, sort_keys=True)


def _wlasciciel(k: Kontekst) -> DaneOsoby | None:
    # Osoba z rolą właściciela to osoba fizyczna JDG. Wycofaną osobę pomija się.
    return next((osoba for osoba in usluga_osoby.osoby(k, Rola.WLASCICIEL) if not osoba.wycofana), None)


def dane_firmy(k: Kontekst, dzien: date) -> DaneFirmy:
    podmiot = baza_firma.podmiot_wiersz(k.conn)
    return DaneFirmy(
        nip=podmiot["nip"],
        regon=podmiot["regon"],
        krs=podmiot["krs"],
        nazwa=_nazwa(k, dzien),
        data_rozpoczecia=date.fromisoformat(podmiot["data_rozpoczecia"]),
        data_zakonczenia=_data_albo_brak(podmiot["data_zakonczenia"]),
    )


def dane_podatnika(k: Kontekst, dzien: date) -> DanePodatnika:
    firma = dane_firmy(k, dzien)
    osoba_fizyczna = k.firma.na_dzien(dzien).forma is Forma.JDG
    wlasciciel = _wlasciciel(k) if osoba_fizyczna else None
    return DanePodatnika(
        nip=firma.nip,
        nazwa=firma.nazwa,
        osoba_fizyczna=osoba_fizyczna,
        imie=None if wlasciciel is None else wlasciciel.imie,
        nazwisko=None if wlasciciel is None else wlasciciel.nazwisko,
        data_urodzenia=None if wlasciciel is None else wlasciciel.data_urodzenia,
        email=_ustawienie(k, KLUCZ_EMAILU, dzien),
        telefon=_ustawienie(k, KLUCZ_TELEFONU, dzien),
        adres=_adres(k, dzien),
    )


def urzad_firmy(k: Kontekst, dzien: date) -> UrzadFirmy | None:
    wiersz = na_dzien(k.conn, "profil_urzad", dzien)
    if wiersz is None:
        return None
    return UrzadFirmy(kod=wiersz["kod"], nazwa=wiersz["nazwa"], adres=wiersz["adres"], nip=wiersz["nip"])


def pkd_firmy(k: Kontekst, dzien: date) -> PkdFirmy | None:
    return _pkd(k, dzien)


def tryb_zaliczek(k: Kontekst, dzien: date) -> TrybZaliczekPit | None:
    wiersz = na_dzien(k.conn, "profil_pit", dzien)
    if wiersz is None or wiersz["zaliczki"] is None:
        return None
    return _TRYB_ZALICZEK[wiersz["zaliczki"]]


def _profil_vat(wiersz: sqlite3.Row) -> ProfilVat:
    czestotliwosc = wiersz["czestotliwosc_jpk"]
    metoda_kasowa = wiersz["metoda_kasowa"]
    return ProfilVat(
        id=wiersz["id"],
        status=_STATUS_VAT[wiersz["status"]],
        czestotliwosc=None if czestotliwosc is None else _CZESTOTLIWOSC_VAT[czestotliwosc],
        metoda_kasowa=None if metoda_kasowa is None else bool(metoda_kasowa),
        podstawa=wiersz["podstawa"],
        od=date.fromisoformat(wiersz["od"]),
        do=_data_albo_brak(wiersz["do"]),
    )


def profil_vat_na_dzien(k: Kontekst, dzien: date) -> ProfilVat | None:
    wiersz = na_dzien(k.conn, "profil_vat", dzien)
    return None if wiersz is None else _profil_vat(wiersz)


def status_vat(k: Kontekst, dzien: date) -> StatusRejestracji:
    # Bez okna `profil_vat` program nie zgaduje statusu: `Cechy` pokazują brak jako zwolnienie.
    profil = profil_vat_na_dzien(k, dzien)
    if profil is None:
        raise Odmowa(
            "rdzen.brak_profilu_vat",
            "Na ten dzień nie ma zapisanego statusu VAT.",
            "Zapisz status VAT od właściwego dnia.",
        )
    return profil.status


def poczatek_dzialalnosci(k: Kontekst) -> date:
    return date.fromisoformat(baza_firma.podmiot_wiersz(k.conn)["data_rozpoczecia"])


def _napis_adresu(adres: AdresFirmy) -> str:
    ulica = " ".join(czesc for czesc in (adres.ulica, adres.nr_domu) if czesc)
    if adres.nr_lokalu:
        ulica = f"{ulica}/{adres.nr_lokalu}"
    miejsce = f"{adres.kod_pocztowy} {adres.miejscowosc}"
    return ", ".join(czesc for czesc in (ulica, miejsce) if czesc)


def _okno(wiersz: sqlite3.Row, rodzaj: RodzajProfilu, nazwa: str, dzien: date) -> OknoProfilu:
    okno = Okno(od=date.fromisoformat(wiersz["od"]), do=_data_albo_brak(wiersz["do"]))
    return OknoProfilu(id=wiersz["id"], rodzaj=rodzaj, nazwa=nazwa, okno=okno, obowiazuje=okno.zawiera(dzien))


def _okna_firmy(k: Kontekst, dzien: date) -> tuple[OknoProfilu, ...]:
    okna: list[OknoProfilu] = []
    for wiersz in baza_firma.okna_profilu(k.conn, "forma_prawna"):
        okna.append(_okno(wiersz, RodzajProfilu.FORMA, _NAZWY_FORMY[wiersz["forma"]], dzien))
    for wiersz in baza_firma.okna_profilu(k.conn, "profil_vat"):
        okna.append(_okno(wiersz, RodzajProfilu.VAT, _NAZWY_VAT[wiersz["status"]], dzien))
    for wiersz in baza_firma.okna_profilu(k.conn, "profil_urzad"):
        nazwa = " ".join(czesc for czesc in (wiersz["kod"], wiersz["nazwa"]) if czesc)
        okna.append(_okno(wiersz, RodzajProfilu.URZAD, nazwa, dzien))
    if k.firma.na_dzien(dzien).forma is Forma.SPOLKA_ZOO:
        for wiersz in baza_firma.okna_profilu(k.conn, "profil_cit"):
            okna.append(_okno(wiersz, RodzajProfilu.PODATEK, _NAZWY_CIT[wiersz["status"]], dzien))
    else:
        for wiersz in baza_firma.okna_profilu(k.conn, "profil_pit"):
            okna.append(_okno(wiersz, RodzajProfilu.PODATEK, _NAZWY_PIT[wiersz["forma"]], dzien))
    return tuple(okna)


def firma_pokaz(k: Kontekst, p: PokazFirme) -> KartaFirmy:
    adres = _adres(k, p.dzien)
    return KartaFirmy(
        firma=dane_firmy(k, p.dzien),
        adres=None if adres is None else _napis_adresu(adres),
        profile=_okna_firmy(k, p.dzien),
    )


def _termin(obliczenie: Obliczenie) -> Termin | None:
    for klucz in _KLUCZE_TERMINOW:
        termin = obliczenie.termin(klucz)
        if termin is not None:
            return termin
    return None


def sprawdz_zmiane(k: Kontekst, p: SprawdzZmiane) -> WynikZmiany:
    if p.dzien_zmiany < OD_ZMIAN:
        return WynikZmiany(
            gdzie="",
            termin=None,
            po_terminie=None,
            zdanie=_ZMIANA_SPRZED_REGULY,
            uwagi=(),
            obliczenie=None,
        )
    obliczenie = policz(
        ZGLOSZENIE_ZMIANY,
        DaneZmiany(zmiana=p.zmiana),
        cechy=k.firma.na_dzien(p.dzien_zmiany),
        na_dzien=p.dzien_zmiany,
        przepisy=k.przepisy,
    )
    gdzie = obliczenie.ustalenie("gdzie").wartosc
    if not isinstance(gdzie, str):
        raise ValueError("Ustalenie gdzie zgłosić zmianę ma zły typ to błąd reguły.")
    termin = _termin(obliczenie)
    if termin is None:
        return WynikZmiany(
            gdzie=gdzie,
            termin=None,
            po_terminie=None,
            zdanie="Przepis nie podaje terminu.",
            uwagi=(),
            obliczenie=obliczenie,
        )
    po_terminie = termin.dzien < k.zegar.dzis()
    zdanie = f"Termin minął {_data(termin.dzien)}." if po_terminie else f"Zgłoś do {_data(termin.dzien)}."
    return WynikZmiany(
        gdzie=gdzie,
        termin=termin.dzien,
        po_terminie=po_terminie,
        zdanie=zdanie,
        uwagi=(_UWAGA_PRZESUNIECIA,),
        obliczenie=obliczenie,
    )


def _sprawdz_regon_firmy(k: Kontekst, regon: str, od: date) -> None:
    # Odmowy REGON wracają z polem `regon` formularza zmiany danych firmy.
    try:
        usluga_regon.sprawdz_regon(k, SprawdzRegon(numer=regon, rodzaj=RodzajRegon.PODMIOT, dzien=od))
    except Odmowa as odmowa:
        raise odmowa.z_polem("regon") from None


def _pkd_z_formularza(glowny: str | None, pozostale: tuple[KodPkd, ...]) -> PkdFirmy:
    kod_glowny = _tekst(glowny)
    if kod_glowny is None:
        raise Odmowa(
            "rdzen.pkd_brak_glownego",
            "Wskaż kod przeważającej działalności.",
            "Wpisz kod główny.",
            pole="pkd_glowny",
        )
    if not _WZOR_PKD.fullmatch(kod_glowny):
        raise Odmowa(
            "rdzen.pkd_bledny",
            "Kod PKD ma postać 62.10.B.",
            "Przepisz kod z wpisu w rejestrze.",
            pole="pkd_glowny",
        )
    widziane = {kod_glowny}
    lista: list[str] = []
    for nr, pozycja in enumerate(pozostale, start=1):
        kod = _tekst(pozycja.kod)
        if kod is None:
            # Pusty wiersz formularza nie jest kodem, więc go pomija.
            continue
        pole = f"pkd_pozostale.{nr}.kod"
        if not _WZOR_PKD.fullmatch(kod):
            raise Odmowa(
                "rdzen.pkd_bledny",
                "Kod PKD ma postać 62.10.B.",
                "Przepisz kod z wpisu w rejestrze.",
                pole=pole,
            )
        if kod in widziane:
            raise Odmowa("rdzen.pkd_powtorzony", "Ten kod jest już na liście.", "Usuń powtórzenie.", pole=pole)
        widziane.add(kod)
        lista.append(kod)
    return PkdFirmy(glowny=kod_glowny, pozostale=tuple(lista))


def biezace_formularz(k: Kontekst) -> ZmienFirme:
    """Dane zapisane dziś, którymi formularz zmiany wypełnia pola. Pole `od` zostaje puste."""
    dzien = k.zegar.dzis()
    podmiot = baza_firma.podmiot_wiersz(k.conn)
    pkd = _pkd(k, dzien)
    adres = _adres(k, dzien)
    return ZmienFirme(
        od=dzien,
        nazwa=_nazwa(k, dzien),
        regon=podmiot["regon"],
        krs=podmiot["krs"],
        email=_ustawienie(k, KLUCZ_EMAILU, dzien),
        telefon=_ustawienie(k, KLUCZ_TELEFONU, dzien),
        pkd_glowny=None if pkd is None else pkd.glowny,
        pkd_pozostale=() if pkd is None else tuple(KodPkd(kod) for kod in pkd.pozostale),
        adres_kraj="" if adres is None else adres.kraj,
        adres_wojewodztwo=None if adres is None else adres.wojewodztwo,
        adres_powiat=None if adres is None else adres.powiat,
        adres_gmina=None if adres is None else adres.gmina,
        adres_miejscowosc="" if adres is None else adres.miejscowosc,
        adres_ulica=None if adres is None else adres.ulica,
        adres_nr_domu="" if adres is None else adres.nr_domu,
        adres_nr_lokalu=None if adres is None else adres.nr_lokalu,
        adres_kod_pocztowy="" if adres is None else adres.kod_pocztowy,
    )


def _slad_json(slad: SladZmiany) -> str:
    dane: dict[str, str | None] = {
        "poprzednia": slad.poprzednia,
        "nowa": slad.nowa,
        "gdzie": slad.gdzie,
        "termin": None if slad.termin is None else slad.termin.isoformat(),
    }
    return json.dumps(dane, ensure_ascii=False, sort_keys=True)


def zmien_firme(k: Kontekst, p: ZmienFirme) -> WynikZmianyFirmy:
    nazwa = _wymagany(p.nazwa, "nazwa")
    regon = _tekst(p.regon)
    krs = _tekst(p.krs)
    email = _tekst(p.email)
    telefon = _tekst(p.telefon)
    adres = AdresFirmy(
        kraj=_wymagany(p.adres_kraj, "adres_kraj"),
        wojewodztwo=_tekst(p.adres_wojewodztwo),
        powiat=_tekst(p.adres_powiat),
        gmina=_tekst(p.adres_gmina),
        miejscowosc=_wymagany(p.adres_miejscowosc, "adres_miejscowosc"),
        ulica=_tekst(p.adres_ulica),
        nr_domu=_wymagany(p.adres_nr_domu, "adres_nr_domu"),
        nr_lokalu=_tekst(p.adres_nr_lokalu),
        kod_pocztowy=_wymagany(p.adres_kod_pocztowy, "adres_kod_pocztowy"),
    )
    pkd = _pkd_z_formularza(p.pkd_glowny, p.pkd_pozostale)
    forma = k.firma.na_dzien(p.od).forma
    if krs is not None:
        if forma is not Forma.SPOLKA_ZOO:
            raise Odmowa(
                "rdzen.krs_nie_dotyczy",
                "Numer KRS ma tylko spółka z o.o.",
                "Zostaw pole puste.",
                pole="krs",
            )
        if not _WZOR_KRS.fullmatch(krs):
            raise Odmowa("rdzen.krs_bledny", "Numer KRS ma 10 cyfr.", "Popraw numer.", pole="krs")
    if regon is not None:
        _sprawdz_regon_firmy(k, regon, p.od)

    podmiot = baza_firma.podmiot_wiersz(k.conn)
    stary_regon = _tekst(podmiot["regon"])
    stary_krs = _tekst(podmiot["krs"])
    stara_nazwa = _nazwa(k, p.od)
    stary_email = _ustawienie(k, KLUCZ_EMAILU, p.od)
    stary_telefon = _ustawienie(k, KLUCZ_TELEFONU, p.od)
    stary_adres = _adres(k, p.od)
    stary_pkd = _pkd(k, p.od)

    zmienia_nazwa = nazwa != stara_nazwa
    zmienia_email = email != stary_email
    zmienia_telefon = telefon != stary_telefon
    zmienia_adres = adres != stary_adres
    zmienia_pkd = pkd != stary_pkd
    zmienia_regon = regon != stary_regon
    zmienia_krs = krs != stary_krs
    if not any(
        (zmienia_nazwa, zmienia_email, zmienia_telefon, zmienia_adres, zmienia_pkd, zmienia_regon, zmienia_krs)
    ):
        raise Odmowa(
            "rdzen.firma_bez_zmian",
            "Dane są takie same jak zapisane.",
            "Zmień pole, które się różni.",
        )

    # Oświadczenia idą w kolejności z opisu: nazwa, adres, kontakt, PKD. Kontakt obejmuje e-mail i telefon.
    oswiadczenia: list[tuple[ZmianaDanych, str, str]] = []
    if zmienia_nazwa:
        oswiadczenia.append((ZmianaDanych.NAZWA_FIRMY, stara_nazwa, nazwa))
    if zmienia_adres:
        oswiadczenia.append((ZmianaDanych.ADRES, _adres_do_json(stary_adres), _adres_do_json(adres)))
    if zmienia_email or zmienia_telefon:
        oswiadczenia.append(
            (
                ZmianaDanych.KONTAKT,
                _kontakt_do_json(stary_email, stary_telefon),
                _kontakt_do_json(email, telefon),
            )
        )
    if zmienia_pkd:
        oswiadczenia.append((ZmianaDanych.PKD, _pkd_do_json(stary_pkd), _pkd_do_json(pkd)))

    zapisane: list[ZapisanaZmiana] = []
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.firma_zmien")
        if zmienia_nazwa:
            usluga_zapisy.zmien_ustawienie(k, KLUCZ_NAZWY, nazwa, p.od)
        if zmienia_email:
            usluga_zapisy.zmien_ustawienie(k, KLUCZ_EMAILU, email or "", p.od)
        if zmienia_telefon:
            usluga_zapisy.zmien_ustawienie(k, KLUCZ_TELEFONU, telefon or "", p.od)
        if zmienia_adres:
            usluga_zapisy.zmien_ustawienie(k, KLUCZ_ADRESU, _adres_do_json(adres), p.od)
        if zmienia_pkd:
            usluga_zapisy.zmien_ustawienie(k, KLUCZ_PKD, _pkd_do_json(pkd), p.od)
        if zmienia_regon or zmienia_krs:
            baza_firma.ustaw_regon_krs(k.conn, regon, krs)
            dziennik.zapisz(
                k,
                "rdzen.firma_zmien",
                "podmiot",
                1,
                _RegonKrs(regon=stary_regon, krs=stary_krs),
                _RegonKrs(regon=regon, krs=krs),
            )
        for zmiana, poprzednia, nowa in oswiadczenia:
            wynik = sprawdz_zmiane(k, SprawdzZmiane(zmiana=zmiana, dzien_zmiany=p.od))
            slad = SladZmiany(poprzednia=poprzednia, nowa=nowa, gdzie=wynik.gdzie, termin=wynik.termin)
            oswiadczenie_id = usluga_zapisy.zapisz_oswiadczenie(
                k,
                RODZAJ_OSWIADCZENIA_ZMIANY,
                zmiana.name,
                Okres(p.od, p.od),
                _slad_json(slad),
                k.zegar.dzis(),
            )
            zapisane.append(ZapisanaZmiana(id=oswiadczenie_id, zmiana=zmiana, wynik=wynik))
    uwagi = (_UWAGA_REGON_KRS,) if zmienia_regon or zmienia_krs else ()
    return WynikZmianyFirmy(od=p.od, zmiany=tuple(zapisane), uwagi=uwagi)


def zmien_urzad(k: Kontekst, p: ZmienUrzad) -> ZmienionyProfil:
    urzad = usluga_kody.urzad_z_wykazu(p.kod, WykazUrzedow.PELNY)
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.urzad_zmien")
        wiersz_id = zmien_od(
            k.conn,
            "profil_urzad",
            p.od,
            {"kod": urzad.kod, "nazwa": urzad.nazwa, "adres": None, "nip": None},
            teraz=k.zegar.teraz(),
        )
        zapisany = ZmienionyProfil(id=wiersz_id, od=p.od)
        dziennik.zapisz(k, "rdzen.urzad_zmien", "profil_urzad", wiersz_id, None, zapisany)
    return zapisany
