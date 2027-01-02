"""Usługi zgłoszeń VAT-R: zapis zdarzenia, odczyt terminu i zmiany danych, status VAT, odnotowanie złożenia.

Zapis oświadczeń i złożeń idzie przez usługi rdzenia. Zobowiązania oddaje funkcja wpisana w spisie modułów.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from eliczydlo.moduly.rdzen import usluga_firma, usluga_profile, usluga_zapisy, usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_firma import Czestotliwosc, StatusRejestracji
from eliczydlo.moduly.rdzen.dane_profile import ZmienVat
from eliczydlo.moduly.rdzen.dane_zapisy import Oswiadczenie
from eliczydlo.moduly.rdzen.dane_zlozenia import (
    KanalZlozenia,
    NoweZlozenie,
    StatusZlozenia,
    ZrodloZlozenia,
)
from eliczydlo.moduly.vat.dane import (
    DaneVatR,
    DaneZmiany,
    OdnotujZgloszenie,
    RodzajZgloszenia,
    SprawdzVatR,
    SprawdzZmianeDanych,
    WynikStatusu,
    ZapiszZdarzenie,
    ZdarzenieVatR,
    ZmianaStatusu,
    Zapisane,
)
from eliczydlo.moduly.vat.reguly_rejestracja import (
    KLUCZE_TERMINOW_VAT_R,
    KLUCZ_OBOWIAZEK,
    KLUCZ_RODZAJ,
    WYBOR_VAT_R,
    WYBOR_ZMIANA_DANYCH,
)
from eliczydlo.silnik.firma import Cechy
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import WARSZAWA
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

KODY_ODMOW: tuple[str, ...] = ("vat.brak_zdarzenia", "vat.brak_czestotliwosci", "vat.kwartal_po_rejestracji")

# Rodzaj oświadczeń rdzenia, w którym zapisuje się zdarzenie VAT-R. Kod to nazwa zdarzenia.
RODZAJ_ZDARZENIA = "vat_zdarzenie"
# Zgłoszenie bez godziny zapisuje się w południe UTC, żeby dzień nie przesunął się przy zmianie strefy.
GODZINA_ZLOZENIA = 12
# Termin VAT-R stoi przed zdarzeniem, więc zdarzenia z końca okresu czyta się z zapasem tyle dni.
ZAPAS_ZDARZEN_DNI = 62


def _dzien_przed(dzien: date) -> date:
    return dzien - timedelta(days=1)


def _ma_cechy(k: Kontekst, dzien: date) -> bool:
    return any(okres.okno.zawiera(dzien) for okres in k.firma.okresy)


def _cechy_przed_zdarzeniem(k: Kontekst, dzien: date) -> Cechy:
    # Cechy bierze się z dnia przed zdarzeniem, bo status czynny od dnia utraty nie zmienia obowiązku zgłoszenia.
    # Gdy firma wtedy nie ma cech, czyli zdarzenie otwiera jej działalność, liczy się dzień zdarzenia.
    przed = _dzien_przed(dzien)
    return k.firma.na_dzien(przed if _ma_cechy(k, przed) else dzien)


def _zarejestrowany(k: Kontekst, dzien: date) -> bool:
    # Brak wiersza profilu przed dniem oznacza, że firma nie była zarejestrowana.
    profil = usluga_firma.profil_vat_na_dzien(k, _dzien_przed(dzien))
    return profil is not None and profil.status is not StatusRejestracji.NIEZAREJESTROWANY


def sprawdz_vat_r(k: Kontekst, s: SprawdzVatR) -> Obliczenie:
    return policz(
        WYBOR_VAT_R,
        DaneVatR(zdarzenie=s.zdarzenie, zarejestrowany=_zarejestrowany(k, s.dzien)),
        cechy=_cechy_przed_zdarzeniem(k, s.dzien),
        na_dzien=s.dzien,
        przepisy=k.przepisy,
    )


def sprawdz_zmiane_danych(k: Kontekst, s: SprawdzZmianeDanych) -> Obliczenie:
    return policz(
        WYBOR_ZMIANA_DANYCH,
        DaneZmiany(
            zarejestrowany=_zarejestrowany(k, s.dzien),
            tylko_dane_z_nip=s.tylko_dane_z_nip,
            zmiana_urzedu=s.zmiana_urzedu,
        ),
        cechy=k.firma.na_dzien(s.dzien),
        na_dzien=s.dzien,
        przepisy=k.przepisy,
    )


def zdarzenia_vat_r(k: Kontekst) -> tuple[Oswiadczenie, ...]:
    # Lista zapisanych zdarzeń nie zależy od okresu, bo złożenie może dotyczyć zdarzenia sprzed wielu miesięcy.
    return usluga_zapisy.oswiadczenia(k, RODZAJ_ZDARZENIA, Okres(date.min, date.max))


def zapisz_zdarzenie(k: Kontekst, z: ZapiszZdarzenie) -> Zapisane:
    oswiadczenie_id = usluga_zapisy.zapisz_oswiadczenie(
        k, RODZAJ_ZDARZENIA, z.zdarzenie.name, Okres(z.dzien, z.dzien), "tak", None,
    )
    return Zapisane(id=oswiadczenie_id)


def _metoda_kasowa(k: Kontekst, od: date, czestotliwosc: Czestotliwosc) -> bool | None:
    # Firma, która była czynna, zachowuje metodę kasową z poprzedniego okna.
    profil = usluga_firma.profil_vat_na_dzien(k, _dzien_przed(od))
    if profil is not None and profil.status is StatusRejestracji.CZYNNY:
        if czestotliwosc is Czestotliwosc.KWARTALNA:
            _sprawdz_kwartal_po_rejestracji(k, od)
        return profil.metoda_kasowa
    # Nowy czynny podatnik rozlicza się miesięcznie przez pierwszych 12 miesięcy i bez metody kasowej.
    if czestotliwosc is Czestotliwosc.KWARTALNA:
        raise Odmowa(
            kod="vat.kwartal_po_rejestracji",
            komunikat="Nowy czynny podatnik rozlicza VAT co miesiąc przez pierwszych 12 miesięcy.",
            co_dalej="Wybierz rozliczenie miesięczne.",
            pole="czestotliwosc",
        )
    return False


def _sprawdz_kwartal_po_rejestracji(k: Kontekst, od: date) -> None:
    # Przez 12 miesięcy od miesiąca rejestracji jako czynny nie stosuje się rozliczenia kwartalnego, art. 99 ust. 3a pkt 1.
    # Zmiana okna czynnego na kwartały nie jest nową rejestracją, więc szukamy początku ciągłego czynnego okresu.
    poczatek = od
    while True:
        wczesniej = usluga_firma.profil_vat_na_dzien(k, _dzien_przed(poczatek))
        if wczesniej is None:
            # Historia zaczyna się od okna czynnego sprzed programu, więc dnia rejestracji nie znamy i nie blokujemy.
            return
        if wczesniej.status is not StatusRejestracji.CZYNNY:
            break
        poczatek = wczesniej.od
    if od < date(poczatek.year + 1, poczatek.month, 1):
        raise Odmowa(
            kod="vat.kwartal_po_rejestracji",
            komunikat="Nowy czynny podatnik rozlicza VAT co miesiąc przez pierwszych 12 miesięcy.",
            co_dalej="Wybierz rozliczenie miesięczne.",
            pole="czestotliwosc",
        )


def zmien_status_vat(k: Kontekst, z: ZmianaStatusu) -> WynikStatusu:
    czestotliwosc: Czestotliwosc | None = None
    metoda_kasowa: bool | None = None
    if z.status is StatusRejestracji.CZYNNY:
        if z.czestotliwosc is None:
            raise Odmowa(
                kod="vat.brak_czestotliwosci",
                komunikat="Nie wiadomo, czy firma rozlicza VAT co miesiąc, czy co kwartał.",
                co_dalej="Wybierz częstotliwość JPK.",
                pole="czestotliwosc",
            )
        czestotliwosc = z.czestotliwosc
        metoda_kasowa = _metoda_kasowa(k, z.od, z.czestotliwosc)
    # Częstotliwość i metoda kasowa dotyczą tylko czynnego podatnika. Formularz ich dla innych statusów nie pokazuje.
    wynik = usluga_profile.zmien_profil_vat(
        k,
        ZmienVat(
            od=z.od,
            status=z.status,
            czestotliwosc=czestotliwosc,
            metoda_kasowa=metoda_kasowa,
            podstawa=z.podstawa,
        ),
    )
    return WynikStatusu(profil_id=wynik.id, status=z.status, od=wynik.od)


def odnotuj_zgloszenie(k: Kontekst, o: OdnotujZgloszenie) -> Zapisane:
    if o.rodzaj is RodzajZgloszenia.VAT_R and o.zdarzenie_id is None:
        raise Odmowa(
            kod="vat.brak_zdarzenia",
            komunikat="Nie wiadomo, czego dotyczy zgłoszenie VAT-R.",
            co_dalej="Najpierw zapisz zdarzenie, potem wybierz je z listy.",
            pole="zdarzenie_id",
        )
    okres = o.dzien.isoformat() if o.zdarzenie_id is None else f"{RODZAJ_ZDARZENIA}:{o.zdarzenie_id}"
    zlozenie_id = usluga_zlozenia.zapisz_zlozenie(
        k,
        NoweZlozenie(
            kanal=KanalZlozenia.URZAD,
            rodzaj=o.rodzaj.value,
            okres=okres,
            zlozono=datetime(o.dzien.year, o.dzien.month, o.dzien.day, GODZINA_ZLOZENIA, tzinfo=UTC),
            status=StatusZlozenia.WYSLANE,
            zrodlo=ZrodloZlozenia.RECZNIE,
            uwagi=o.sposob,
        ),
    )
    return Zapisane(id=zlozenie_id)


def zobowiazania_vat_r(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    zdarzenia = usluga_zapisy.oswiadczenia(
        k, RODZAJ_ZDARZENIA, Okres(okres.od, okres.do + timedelta(days=ZAPAS_ZDARZEN_DNI)),
    )
    zlozenia = tuple(
        z
        for z in usluga_zlozenia.zlozenia(k, KanalZlozenia.URZAD, RodzajZgloszenia.VAT_R.value, None)
        if z.status is not StatusZlozenia.ODRZUCONE
    )
    wynik: list[Zobowiazanie] = []
    for wpis in zdarzenia:
        zdarzenie = ZdarzenieVatR[wpis.kod]
        try:
            obliczenie = sprawdz_vat_r(k, SprawdzVatR(zdarzenie=zdarzenie, dzien=wpis.od))
        except Odmowa as odmowa:
            # Firma już czynna nie ma zgłoszenia do zrobienia, więc zdarzenie nie tworzy zobowiązania.
            if odmowa.kod == "vat.juz_czynny":
                continue
            raise
        if obliczenie.ustalenie(KLUCZ_OBOWIAZEK).wartosc is not True:
            continue
        klucz_terminu = KLUCZE_TERMINOW_VAT_R.get(zdarzenie)
        if klucz_terminu is None:
            continue
        termin = obliczenie.termin(klucz_terminu)
        if termin is None or not okres.od <= termin.dzien <= okres.do:
            continue
        rodzaj = obliczenie.ustalenie(KLUCZ_RODZAJ).wartosc
        if not isinstance(rodzaj, str):
            raise ValueError("Rodzaj zgłoszenia VAT-R musi być napisem, to błąd programu.")
        zlozono = [z.zlozono for z in zlozenia if z.okres == f"{RODZAJ_ZDARZENIA}:{wpis.id}"]
        zalatwiono = min(zlozono).astimezone(WARSZAWA).date() if zlozono else None
        wynik.append(
            Zobowiazanie(
                klucz="VAT-R",
                nazwa=rodzaj,
                kwota=None,
                termin=termin,
                encja="oswiadczenie",
                encja_id=str(wpis.id),
                zalatwiono=zalatwiono,
            )
        )
    return tuple(wynik)

