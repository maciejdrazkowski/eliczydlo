"""Usługa zgłoszeń ZUA, ZZA i ZWUA: jedyny pisarz pliku KEDU, przygotowanie z umowy i dane osoby do ZUS."""

from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

from lxml import etree

from eliczydlo import __version__
from eliczydlo.moduly.place import usluga_osoba
from eliczydlo.moduly.place import usluga_umowy as usluga
from eliczydlo.moduly.place.dane_kedu_zgloszenia import (
    AdresZgloszenia,
    DaneDoZus,
    DaneZgloszeniaKedu,
    OsobaZgloszenia,
    PrzyczynaWyrejestrowania,
    PrzygotujZgloszenie,
    RodzajZgloszenia,
    UstanieStosunkuPracy,
    ZakresUbezpieczen,
    ZapiszDaneDoZus,
)
from eliczydlo.moduly.place.dane_osoba import RodzajStatusu
from eliczydlo.moduly.place.dane_umowa import RodzajUmowy, UmowaPlacowa
from eliczydlo.moduly.rdzen import usluga_firma, usluga_kody, usluga_osoby
from eliczydlo.moduly.rdzen.dane_osoby import AdresZus, DaneOsoby, UzupelnijOsobe
from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja

# Przestrzeń nazw i wersja schematu: zmiana oznacza nowy plik XSD, więc stałe są tu, obok pliku.
PRZESTRZEN_NAZW = "http://www.zus.pl/2026/KEDU_5_7"
WERSJA_SCHEMATU = "1"
# Nagłówek KEDU identyfikuje program; konfiguracja instancji jeszcze nie podaje producenta, więc jest domyślny.
PRODUCENT_PROGRAMU = "eliczydlo.pl"
SYMBOL_PROGRAMU = "eliczydlo"

KLUCZ_KODY_TRYBU_USTANIA = "place.kody_trybu_ustania"
# Przy wygaśnięciu stosunku pracy źródła nie zgadzają się, czy blok V się wypełnia,
# więc program takiego ZWUA nie przygotowuje.
_KODY_WYGASNIECIA = frozenset(f"{numer}W" for numer in range(47, 54))
# Blok V ZWUA (ustanie stosunku pracy) występuje tylko przy tych przyczynach wyrejestrowania.
_PRZYCZYNY_Z_BLOKIEM_V = frozenset({PrzyczynaWyrejestrowania.USTANIE_TYTULU, PrzyczynaWyrejestrowania.ZGON})
_KOD_PODSTAWY_OPIS = "550"
_ZAKRES_KODOW_PODSTAWY = range(400, 464)
_PLIK_XSD = Path(__file__).parent / "schematy" / "kedu_5_7.xsd"
_PLIK_DSIG = Path(__file__).parent / "schematy" / "xmldsig-core-schema.xsd"
_ADRES_DSIG = "http://www.w3.org/TR/xmldsig-core/xmldsig-core-schema.xsd"
_WAGI_PESEL = (1, 3, 7, 9, 1, 3, 7, 9, 1, 3)
# Dziesiątki miesiąca w PESEL niosą wiek: 0 to 1900, 1 to 2000, 2 to 2100, 3 to 2200, 4 to 1800.
_WIEK_WG_DZIESIATEK_MIESIACA = (1900, 2000, 2100, 2200, 1800)

_DOKUMENT = {
    RodzajZgloszenia.ZUA: "ZUSZUA",
    RodzajZgloszenia.ZZA: "ZUSZZA",
    RodzajZgloszenia.ZWUA: "ZUSZWUA",
}


def buduj_zgloszenie(k: Kontekst, dane: DaneZgloszeniaKedu) -> bytes:
    """Jedyny pisarz zgłoszeń: sprawdza reguły rodzaju i zwraca plik zgodny ze schematem."""
    zakres = _sprawdz_zakres(dane)
    if dane.rodzaj is RodzajZgloszenia.ZWUA:
        _sprawdz_wyrejestrowanie(k, dane)
    return _waliduj(_zbuduj_kedu(dane, zakres))


def zdarzenie_zgloszenia(k: Kontekst, umowa_id: int, rodzaj: RodzajZgloszenia) -> date:
    """Dzień, którego dotyczy zgłoszenie: początek umowy, a przy ZWUA jej ostatni dzień."""
    u = usluga.umowa(k, umowa_id)
    if rodzaj is RodzajZgloszenia.ZWUA:
        if u.okno.do is None:
            raise Odmowa(
                "place.zgloszenie_bez_konca_umowy",
                "Umowa jeszcze trwa, więc nie ma dnia końca.",
                "Wpisz koniec umowy.",
                pole="umowa_id",
            )
        return u.okno.do
    return u.okno.od


def przygotuj_zgloszenie(k: Kontekst, p: PrzygotujZgloszenie) -> bytes:
    """Składa zgłoszenie z umowy: tytuł, osoba, zakres składek z okna oraz status prawa i niepełnosprawności."""
    u = usluga.umowa(k, p.umowa_id)
    zdarzenie = zdarzenie_zgloszenia(k, p.umowa_id, p.rodzaj)
    tytul = usluga.tytul_umowy(k, u, zdarzenie)
    if tytul is None:
        raise Odmowa(
            "place.zgloszenie_bez_tytulu",
            "Ta umowa nie daje tytułu do ubezpieczeń.",
            "Nie składaj zgłoszenia.",
            pole="umowa_id",
        )
    # Brak wpisu prawa albo niepełnosprawności to 0, a orzeczenie nieprzedłożone płatnikowi też jest 0.
    prawo = usluga_osoba.status_osoby(k, u.osoba_id, RodzajStatusu.EMERYTURA_RENTA, zdarzenie) or "0"
    niepelnosprawnosc = (
        usluga_osoba.status_osoby(k, u.osoba_id, RodzajStatusu.NIEPELNOSPRAWNOSC_TYTUL, zdarzenie) or "0"
    )
    dane = DaneZgloszeniaKedu(
        rodzaj=p.rodzaj,
        nip_platnika=usluga_firma.dane_firmy(k, zdarzenie).nip,
        osoba=_osoba(k, u),
        kod_tytulu=usluga_kody.pelny_kod_tytulu(k, zdarzenie, tytul, prawo, niepelnosprawnosc),
        zdarzenie=zdarzenie,
        zakres=None if p.rodzaj is RodzajZgloszenia.ZWUA else _zakres(u),
        przyczyna=p.przyczyna,
        ustanie=_ustanie_pracownika(p, u),
    )
    return buduj_zgloszenie(k, dane)


def dane_do_zus(k: Kontekst, osoba_id: int) -> DaneDoZus:
    """Dane osoby potrzebne do zgłoszenia; `brakuje` wymienia pola, których nie ma w karcie."""
    z = usluga_osoby.dane_zus_osoby(k, osoba_id)
    zameldowanie = _adres_z_zus(z.zameldowanie)
    brakuje = tuple(
        nazwa
        for nazwa, brak in (
            ("nazwisko_rodowe", z.nazwisko_rodowe is None),
            ("obywatelstwo", z.obywatelstwo is None),
            ("kod_zawodu", z.kod_zawodu is None),
            ("kod_nfz", z.kod_oddzialu_nfz is None),
            ("zameldowanie", zameldowanie is None),
        )
        if brak
    )
    return DaneDoZus(
        osoba_id=osoba_id,
        nazwisko_rodowe=z.nazwisko_rodowe,
        obywatelstwo=z.obywatelstwo,
        kod_zawodu=z.kod_zawodu,
        kod_nfz=z.kod_oddzialu_nfz,
        zameldowanie=zameldowanie,
        korespondencja=_adres_z_zus(z.korespondencja),
        brakuje=brakuje,
    )


def zapisz_dane_do_zus(k: Kontekst, p: ZapiszDaneDoZus) -> int:
    """Zapisuje dane ZUS wskazanej osoby; pozostałych pól karty nie rusza."""
    with transakcja(k.conn):
        usluga_osoby.uzupelnij_osobe(
            k,
            UzupelnijOsobe(
                osoba_id=p.osoba_id,
                kod_zawodu=p.kod_zawodu,
                kod_oddzialu_nfz=p.kod_nfz,
                obywatelstwo=p.obywatelstwo,
                zameldowanie=_adres_na_zus(p.zameldowanie),
                korespondencja=None if p.korespondencja is None else _adres_na_zus(p.korespondencja),
                nazwisko_rodowe=p.nazwisko_rodowe,
            ),
        )
    return p.osoba_id


def _sprawdz_zakres(dane: DaneZgloszeniaKedu) -> ZakresUbezpieczen | None:
    """ZUA jest dla ubezpieczeń społecznych, ZZA tylko dla zdrowotnej. Zwraca zakres ZUA, już sprawdzony."""
    zakres = dane.zakres
    spoleczne = zakres is not None and any(
        (zakres.emerytalne, zakres.rentowe, zakres.chorobowe, zakres.wypadkowe)
    )
    if dane.rodzaj is RodzajZgloszenia.ZUA:
        if zakres is None or not spoleczne:
            raise _odmowa_zua_bez_spolecznych()
        return zakres
    if dane.rodzaj is RodzajZgloszenia.ZZA and spoleczne:
        raise Odmowa(
            "place.zgloszenie_zza_ze_spolecznymi",
            "Ta osoba ma składki społeczne.",
            "Przygotuj ZUA.",
            pole="rodzaj",
        )
    return None


def _sprawdz_wyrejestrowanie(k: Kontekst, dane: DaneZgloszeniaKedu) -> None:
    if dane.przyczyna is None:
        raise _brak_przyczyny()
    ustanie = dane.ustanie
    if ustanie is None:
        return
    tabela = k.przepisy.tabela(KLUCZ_KODY_TRYBU_USTANIA, dane.zdarzenie)
    if not any(wiersz.kod == ustanie.kod_trybu for wiersz in tabela.wiersze):
        raise Odmowa(
            "place.zgloszenie_kod_nieznany",
            "Nie ma takiego kodu.",
            "Wybierz kod z listy.",
            pole="ustanie.kod_trybu",
        )
    if ustanie.kod_trybu in _KODY_WYGASNIECIA:
        raise Odmowa(
            "place.zwua_wygasniecie_nieobslugiwane",
            "Program nie przygotuje ZWUA przy wygaśnięciu umowy.",
            "Złóż ZWUA w eZUS.",
            pole="ustanie.kod_trybu",
        )
    if ustanie.kod_podstawy == _KOD_PODSTAWY_OPIS:
        if not ustanie.podstawa_opis:
            raise Odmowa(
                "place.zgloszenie_brak_opisu_podstawy",
                "Przy kodzie 550 trzeba podać przepis.",
                "Wpisz przepis.",
                pole="ustanie.podstawa_opis",
            )
    elif not _kod_podstawy_z_zakresu(ustanie.kod_podstawy):
        raise Odmowa(
            "place.zgloszenie_kod_nieznany",
            "Nie ma takiego kodu.",
            "Wybierz kod z listy.",
            pole="ustanie.kod_podstawy",
        )


def _kod_podstawy_z_zakresu(kod: str) -> bool:
    return len(kod) == 3 and kod.isdigit() and int(kod) in _ZAKRES_KODOW_PODSTAWY


def _osoba(k: Kontekst, u: UmowaPlacowa) -> OsobaZgloszenia:
    osoba: DaneOsoby = usluga_osoby.osoba(k, u.osoba_id)
    if osoba.pesel is None:
        raise _brak_danych("pesel")
    if not _pesel_zgodny(osoba.pesel, osoba.data_urodzenia):
        raise Odmowa(
            "place.zgloszenie_pesel",
            "PESEL jest błędny albo nie zgadza się z datą urodzenia.",
            "Popraw kartę osoby.",
            pole="umowa_id",
        )
    dane = dane_do_zus(k, u.osoba_id)
    if dane.brakuje:
        raise _brak_danych(dane.brakuje[0])
    return OsobaZgloszenia(
        pesel=osoba.pesel,
        nazwisko=osoba.nazwisko,
        imie=osoba.imie,
        data_urodzenia=osoba.data_urodzenia,
        nazwisko_rodowe=_wymagane(dane.nazwisko_rodowe, "nazwisko_rodowe"),
        obywatelstwo=_wymagane(dane.obywatelstwo, "obywatelstwo"),
        plec="K" if osoba.kobieta else "M",
        kod_zawodu=_wymagane(dane.kod_zawodu, "kod_zawodu"),
        kod_nfz=_wymagane(dane.kod_nfz, "kod_nfz"),
        zameldowanie=_wymagane(dane.zameldowanie, "zameldowanie"),
        zamieszkanie=None,
        korespondencja=dane.korespondencja,
    )


def _zakres(u: UmowaPlacowa) -> ZakresUbezpieczen:
    return ZakresUbezpieczen(
        emerytalne=Skladka.EMERYTALNE in u.skladki,
        rentowe=Skladka.RENTOWE in u.skladki,
        chorobowe=Skladka.CHOROBOWE in u.skladki,
        wypadkowe=Skladka.WYPADKOWE in u.skladki,
        zdrowotne=Skladka.ZDROWOTNE in u.skladki,
        # Umowa z 3-1 nie niesie dobrowolnego chorobowego, więc blok VIII się nie wypełnia.
        dobrowolne_chorobowe_od=None,
    )


def _ustanie_pracownika(p: PrzygotujZgloszenie, u: UmowaPlacowa) -> UstanieStosunkuPracy | None:
    # Blok V dotyczy tylko pracownika przy przyczynie 100 albo 500, więc dane końca umowy zbiera się tylko tam.
    pracownik = u.rodzaj is RodzajUmowy.UMOWA_O_PRACE
    if p.rodzaj is not RodzajZgloszenia.ZWUA or not pracownik or p.przyczyna not in _PRZYCZYNY_Z_BLOKIEM_V:
        return None
    if p.ustanie is None:
        raise Odmowa(
            "place.zgloszenie_brak_ustania",
            "Wyrejestrowanie pracownika wymaga danych o końcu umowy.",
            "Wpisz tryb, podstawę i kto zakończył umowę.",
            pole="ustanie",
        )
    return p.ustanie


def _pesel_zgodny(pesel: str, urodzony: date) -> bool:
    if len(pesel) != 11 or not pesel.isdigit():
        return False
    suma = sum(int(cyfra) * waga for cyfra, waga in zip(pesel[:10], _WAGI_PESEL, strict=True))
    if (10 - suma % 10) % 10 != int(pesel[10]):
        return False
    miesiac = int(pesel[2:4])
    rok = _WIEK_WG_DZIESIATEK_MIESIACA[miesiac // 20] + int(pesel[0:2])
    return (rok, miesiac % 20, int(pesel[4:6])) == (urodzony.year, urodzony.month, urodzony.day)


def _adres_z_zus(adres: AdresZus | None) -> AdresZgloszenia | None:
    # Adres bez kodu, miejscowości albo numeru domu nie wystarcza do zgłoszenia, więc traktujemy go jak brak.
    if adres is None or adres.kod is None or adres.miejscowosc is None or adres.dom is None:
        return None
    return AdresZgloszenia(
        kod_pocztowy=adres.kod,
        miejscowosc=adres.miejscowosc,
        gmina=adres.gmina,
        ulica=adres.ulica,
        numer_domu=adres.dom,
        numer_lokalu=adres.lokal,
        telefon=adres.telefon,
    )


def _adres_na_zus(adres: AdresZgloszenia) -> AdresZus:
    return AdresZus(
        kod=adres.kod_pocztowy,
        miejscowosc=adres.miejscowosc,
        gmina=adres.gmina,
        ulica=adres.ulica,
        dom=adres.numer_domu,
        lokal=adres.numer_lokalu,
        telefon=adres.telefon,
    )


def _wymagane[T](wartosc: T | None, pole: str) -> T:
    if wartosc is None:
        raise _brak_danych(pole)
    return wartosc


def _brak_danych(pole: str) -> Odmowa:
    return Odmowa(
        "place.zgloszenie_brak_danych",
        f"W karcie osoby brakuje: {pole}.",
        "Uzupełnij dane osoby do ZUS.",
        pole=pole,
    )


def _odmowa_zua_bez_spolecznych() -> Odmowa:
    return Odmowa(
        "place.zgloszenie_zua_bez_spolecznych",
        "Ta osoba ma tylko składkę zdrowotną.",
        "Przygotuj ZZA.",
        pole="rodzaj",
    )


def _brak_przyczyny() -> Odmowa:
    return Odmowa(
        "place.zgloszenie_brak_przyczyny",
        "Nie podano przyczyny wyrejestrowania.",
        "Wybierz przyczynę.",
        pole="przyczyna",
    )


def _zbuduj_kedu(dane: DaneZgloszeniaKedu, zakres: ZakresUbezpieczen | None) -> etree._Element:
    root = etree.Element(f"{{{PRZESTRZEN_NAZW}}}KEDU", nsmap={None: PRZESTRZEN_NAZW}, wersja_schematu=WERSJA_SCHEMATU)
    program = _el(_el(root, "naglowek.KEDU"), "program")
    _el(program, "producent", PRODUCENT_PROGRAMU)
    _el(program, "symbol", SYMBOL_PROGRAMU)
    _el(program, "wersja", __version__)
    dokument = _el(root, _DOKUMENT[dane.rodzaj])
    dokument.set("id_dokumentu", "1")
    _prawda(_el(dokument, "I"), "p1", True)
    _blok_identyfikacji(dokument, dane)
    if dane.rodzaj is RodzajZgloszenia.ZWUA:
        _zwua(dokument, dane)
    elif dane.rodzaj is RodzajZgloszenia.ZUA:
        if zakres is None:
            raise _odmowa_zua_bez_spolecznych()
        _zua(dokument, dane, zakres)
    else:
        _zza(dokument, dane)
    return root


def _blok_identyfikacji(dokument: etree._Element, dane: DaneZgloszeniaKedu) -> None:
    osoba = dane.osoba
    _el(_el(dokument, "II"), "p1", dane.nip_platnika)
    iii = _el(dokument, "III")
    _el(iii, "p1", osoba.pesel)
    _el(iii, "p5", osoba.nazwisko)
    _el(iii, "p6", osoba.imie.upper())
    _el(iii, "p7", _data(osoba.data_urodzenia))


def _blok_osoby_i_tytulu(dokument: etree._Element, dane: DaneZgloszeniaKedu) -> etree._Element:
    """Bloki IV i V wspólne dla ZUA i ZZA; V/p1 to kod tytułu, a V/p2 kod zawodu występuje tylko w ZZA."""
    osoba = dane.osoba
    iv = _el(dokument, "IV")
    _el(iv, "p2", osoba.nazwisko_rodowe)
    _el(iv, "p3", osoba.obywatelstwo)
    _el(iv, "p4", osoba.plec)
    v = _el(dokument, "V")
    _kod_tytulu(_el(v, "p1"), dane.kod_tytulu)
    return v


def _zua(dokument: etree._Element, dane: DaneZgloszeniaKedu, zakres: ZakresUbezpieczen) -> None:
    osoba = dane.osoba
    _blok_osoby_i_tytulu(dokument, dane)
    vi = _el(dokument, "VI")
    _el(vi, "p1", _data(dane.zdarzenie))
    _prawda(vi, "p2", zakres.emerytalne)
    _prawda(vi, "p3", zakres.rentowe)
    _prawda(vi, "p4", zakres.chorobowe)
    _prawda(vi, "p5", zakres.wypadkowe)
    if zakres.zdrowotne:
        vii = _el(dokument, "VII")
        _el(vii, "p1", _data(dane.zdarzenie))
        _el(vii, "p2", osoba.kod_nfz)
    if zakres.dobrowolne_chorobowe_od is not None:
        viii = _el(dokument, "VIII")
        _prawda(viii, "p5", True)
        _el(viii, "p6", _data(zakres.dobrowolne_chorobowe_od))
    _el(_el(dokument, "X"), "p1", osoba.kod_zawodu)
    _adres_zameldowania(_el(dokument, "XI"), osoba.zameldowanie)
    if osoba.zamieszkanie is not None:
        _adres_zameldowania(_el(dokument, "XII"), osoba.zamieszkanie)
    if osoba.korespondencja is not None:
        _adres_korespondencji(_el(dokument, "XIII"), osoba.korespondencja)


def _zza(dokument: etree._Element, dane: DaneZgloszeniaKedu) -> None:
    osoba = dane.osoba
    v = _blok_osoby_i_tytulu(dokument, dane)
    _el(v, "p2", osoba.kod_zawodu)
    vi = _el(dokument, "VI")
    _el(vi, "p1", _data(dane.zdarzenie))
    _el(vi, "p2", osoba.kod_nfz)
    _adres_zameldowania(_el(dokument, "VIII"), osoba.zameldowanie)
    if osoba.zamieszkanie is not None:
        _adres_zameldowania(_el(dokument, "IX"), osoba.zamieszkanie)
    if osoba.korespondencja is not None:
        _adres_korespondencji(_el(dokument, "X"), osoba.korespondencja)


def _zwua(dokument: etree._Element, dane: DaneZgloszeniaKedu) -> None:
    przyczyna = dane.przyczyna
    if przyczyna is None:
        raise _brak_przyczyny()
    iv = _el(dokument, "IV")
    _kod_tytulu(_el(iv, "p1"), dane.kod_tytulu)
    _el(iv, "p2", _data(dane.zdarzenie + timedelta(days=1)))
    _el(iv, "p3", przyczyna.value)
    ustanie = dane.ustanie
    if ustanie is None or przyczyna not in _PRZYCZYNY_Z_BLOKIEM_V:
        return
    v = _el(dokument, "V")
    _el(v, "p1", _data(ustanie.ostatni_dzien))
    _el(v, "p2", ustanie.kod_trybu)
    _el(v, "p3", ustanie.kod_podstawy)
    if ustanie.kod_podstawy == _KOD_PODSTAWY_OPIS:
        _el(v, "p4", ustanie.podstawa_opis)
    _el(v, "p5", ustanie.inicjatywa.value)


def _kod_tytulu(wezel: etree._Element, kod: str) -> None:
    # Sześć cyfr kodu: cztery podstawowe, cyfra prawa do emerytury albo renty, cyfra niepełnosprawności.
    _el(wezel, "p1", kod[0:4])
    _el(wezel, "p2", kod[4:5])
    _el(wezel, "p3", kod[5:6])


def _adres_zameldowania(wezel: etree._Element, adres: AdresZgloszenia) -> None:
    _el(wezel, "p1", adres.kod_pocztowy)
    _el(wezel, "p2", adres.miejscowosc)
    _pole(wezel, "p3", adres.gmina)
    _pole(wezel, "p4", adres.ulica)
    _el(wezel, "p5", adres.numer_domu)
    _pole(wezel, "p6", adres.numer_lokalu)
    _pole(wezel, "p7", adres.telefon)


def _adres_korespondencji(wezel: etree._Element, adres: AdresZgloszenia) -> None:
    _el(wezel, "p1", adres.kod_pocztowy)
    _el(wezel, "p2", adres.miejscowosc)
    _pole(wezel, "p3", adres.ulica)
    _el(wezel, "p4", adres.numer_domu)
    _pole(wezel, "p5", adres.numer_lokalu)
    _pole(wezel, "p7", adres.telefon)


def _waliduj(root: etree._Element) -> bytes:
    schemat = _schemat()
    if not schemat.validate(root):
        blad = schemat.error_log[0].message
        raise Odmowa(
            "place.zgloszenie_niezgodne",
            f"Plik nie przechodzi kontroli schematu ZUS: {blad}.",
            "Zgłoś ten błąd i złóż dokument w eZUS.",
        )
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8")


class _RozwiazywaczDsig(etree.Resolver):
    # Schemat KEDU importuje podpis XML z adresu w sieci; program czyta go z kopii obok, bez sieci.
    def resolve(self, url: str, pubid: str | None, context: object) -> object:
        if url == _ADRES_DSIG:
            return self.resolve_filename(str(_PLIK_DSIG), context)
        return None


@lru_cache(maxsize=None)
def _schemat() -> etree.XMLSchema:
    parser = etree.XMLParser()
    parser.resolvers.add(_RozwiazywaczDsig())
    return etree.XMLSchema(etree.parse(str(_PLIK_XSD), parser))


def _data(dzien: date) -> str:
    # Typ daty w schemacie to xs:date, czyli RRRR-MM-DD.
    return dzien.isoformat()


def _el(rodzic: etree._Element, nazwa: str, tekst: str | None = None) -> etree._Element:
    wezel = etree.SubElement(rodzic, f"{{{PRZESTRZEN_NAZW}}}{nazwa}")
    if tekst is not None:
        wezel.text = tekst
    return wezel


def _pole(rodzic: etree._Element, nazwa: str, wartosc: str | None) -> None:
    # Pusta wartość to brak elementu, tak jak w schemacie ZUS.
    if wartosc:
        _el(rodzic, nazwa, wartosc)


def _prawda(rodzic: etree._Element, nazwa: str, flaga: bool) -> None:
    if flaga:
        _el(rodzic, nazwa, "true")
