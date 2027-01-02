"""Plik zgłoszenia ZUA, ZZA albo ZWUA dla osoby: składa dane z okresu i woła budowę pliku z modułu `place`.

Plik program nie wysyła i nie uznaje za złożony. Złożenie odnotowuje się osobno, przez `odnotuj_zgloszenie`.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.place import usluga as place_usluga
from eliczydlo.moduly.place import usluga_osoba as place_osoba
from eliczydlo.moduly.place import usluga_zgloszenia as place_zgloszenie
from eliczydlo.moduly.place.dane_kedu_zgloszenia import (
    AdresZgloszenia,
    DaneZgloszeniaKedu,
    OsobaZgloszenia,
    RodzajZgloszenia,
    ZakresUbezpieczen,
)
from eliczydlo.moduly.place.dane_osoba import RodzajStatusu
from eliczydlo.moduly.rdzen import usluga_firma, usluga_kody, usluga_osoby
from eliczydlo.moduly.zus import usluga_kartoteka
from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.moduly.zus.dane_zgloszenia import PlikZgloszenia, RodzajDokumentu
from eliczydlo.moduly.zus.reguly_tytul import brak_prawa_do_swiadczenia
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.pliki import Plik

# Typ pliku zgłoszeń: wszystkie wzory, które program wydaje urzędom, są XML.
TYP_PLIKU_ZGLOSZENIA = "application/xml"


def plik_zgloszenia(k: Kontekst, p: PlikZgloszenia) -> Plik:
    if p.rodzaj is RodzajDokumentu.ZWUA and p.przyczyna is None:
        raise Odmowa(
            "zus.brak_przyczyny_wyrejestrowania",
            "Nie podano przyczyny wyrejestrowania.",
            "Wybierz przyczynę.",
            pole="przyczyna",
        )
    kod_okresu, zakres = _kod_i_zakres(k, p.osoba_id, p.zdarzenie)
    prawo = place_osoba.status_osoby(k, p.osoba_id, RodzajStatusu.EMERYTURA_RENTA, p.zdarzenie)
    if prawo is None:
        raise brak_prawa_do_swiadczenia()
    # Brak statusu niepełnosprawności to 0, bo ten kod znaczy też „nieprzedłożone”.
    niepelnosprawnosc = place_osoba.status_osoby(k, p.osoba_id, RodzajStatusu.NIEPELNOSPRAWNOSC_TYTUL, p.zdarzenie)
    kod_tytulu = usluga_kody.pelny_kod_tytulu(
        k, p.zdarzenie, kod_okresu, prawo, "0" if niepelnosprawnosc is None else niepelnosprawnosc
    )
    dane = DaneZgloszeniaKedu(
        rodzaj=RodzajZgloszenia[p.rodzaj.name],
        nip_platnika=usluga_firma.dane_firmy(k, p.zdarzenie).nip,
        osoba=_osoba(k, p.osoba_id),
        kod_tytulu=kod_tytulu,
        zdarzenie=p.zdarzenie,
        # Zakres opisuje ubezpieczenia, które trwają. Przy wyrejestrowaniu nie ma czego podać.
        zakres=None if p.rodzaj is RodzajDokumentu.ZWUA else zakres,
        przyczyna=p.przyczyna,
        ustanie=None,
    )
    return Plik(
        nazwa=f"zgloszenie-{p.rodzaj.value.lower()}-{p.zdarzenie.isoformat()}.xml",
        typ_mime=TYP_PLIKU_ZGLOSZENIA,
        tresc=place_zgloszenie.buduj_zgloszenie(k, dane),
    )


def _kod_i_zakres(k: Kontekst, osoba_id: int, dzien: date) -> tuple[str, ZakresUbezpieczen]:
    # Okres wspólnika ma pierwszeństwo, bo wspólnik zgłasza się z własnego wiersza tabeli okresu.
    okres = Okres(dzien, dzien)
    for wspolnik in usluga_kartoteka.okresy_wspolnika(k, osoba_id, okres):
        zakres = ZakresUbezpieczen(
            emerytalne=True,
            rentowe=True,
            chorobowe=wspolnik.chorobowa is True,
            wypadkowe=True,
            zdrowotne=True,
            dobrowolne_chorobowe_od=None,
        )
        return _wymagany_kod(wspolnik.kod_tytulu), zakres
    for wpis in usluga_kartoteka.okresy(k, osoba_id, okres):
        zakres = ZakresUbezpieczen(
            emerytalne=Skladka.EMERYTALNE in wpis.zakres,
            rentowe=Skladka.RENTOWE in wpis.zakres,
            chorobowe=Skladka.CHOROBOWE in wpis.zakres,
            wypadkowe=Skladka.WYPADKOWE in wpis.zakres,
            zdrowotne=True,
            dobrowolne_chorobowe_od=None,
        )
        return wpis.kod_tytulu, zakres
    raise Odmowa(
        "zus.zgloszenie_brak_okresu",
        "Nie ma okresu ubezpieczenia tej osoby w dniu zdarzenia.",
        "Wpisz okres ubezpieczenia albo okres wspólnika.",
        pole="osoba_id",
    )


def _wymagany_kod(kod: str | None) -> str:
    if kod is None:
        raise Odmowa(
            "zus.kod_tytulu",
            "Nie podano kodu tytułu ubezpieczenia.",
            "Wpisz cztery cyfry kodu tytułu.",
            pole="kod_tytulu",
        )
    return kod


def _osoba(k: Kontekst, osoba_id: int) -> OsobaZgloszenia:
    osoba = usluga_osoby.osoba(k, osoba_id)
    dane = place_usluga.dane_do_zus(k, osoba_id)
    if osoba.pesel is None:
        raise _brak_danych("pesel")
    if dane.brakuje:
        raise _brak_danych(dane.brakuje[0])
    return OsobaZgloszenia(
        pesel=osoba.pesel,
        nazwisko=osoba.nazwisko,
        imie=osoba.imie,
        data_urodzenia=osoba.data_urodzenia,
        nazwisko_rodowe=_wypelnione(dane.nazwisko_rodowe, "nazwisko_rodowe"),
        obywatelstwo=_wypelnione(dane.obywatelstwo, "obywatelstwo"),
        plec="K" if osoba.kobieta else "M",
        kod_zawodu=_wypelnione(dane.kod_zawodu, "kod_zawodu"),
        kod_nfz=_wypelnione(dane.kod_nfz, "kod_nfz"),
        zameldowanie=_adres_wymagany(dane.zameldowanie, "zameldowanie"),
        zamieszkanie=None,
        korespondencja=dane.korespondencja,
    )


def _wypelnione(wartosc: str | None, pole: str) -> str:
    if wartosc is None:
        raise _brak_danych(pole)
    return wartosc


def _adres_wymagany(adres: AdresZgloszenia | None, pole: str) -> AdresZgloszenia:
    if adres is None:
        raise _brak_danych(pole)
    return adres


def _brak_danych(pole: str) -> Odmowa:
    return Odmowa(
        "place.zgloszenie_brak_danych",
        "Brakuje danych osoby potrzebnych do zgłoszenia.",
        "Uzupełnij wskazane pole.",
        pole=pole,
    )
