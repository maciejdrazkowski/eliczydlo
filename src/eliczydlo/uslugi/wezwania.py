"""Wezwanie do zapłaty dla nieopłaconej faktury sprzedaży
(`uslugi/wezwania.py`).

Wspólna droga CLI (`faktury wezwanie`), okna i strony. Arytmetyka
odsetek i rekompensaty oraz treść dokumentu leżą w `faktury.wezwanie`;
ta warstwa czyta fakturę z bazy, odmawia, gdy wezwanie nie może powstać,
zapisuje PDF i dowód w dzienniku zdarzeń.

Kurs euro dla rekompensaty NIE jest tu pobierany: program sieciowy
pobranie kursu robi wyłącznie na polecenie (moduł `uslugi.kursy`), a do
`wystaw` kurs przychodzi ZATWIERDZONY przez człowieka, razem z numerem
tabeli i datą publikacji, i wchodzi do treści dokumentu jako dane źródła.
`przygotuj` podaje, który dzień podać modułowi kursów
(`dzien_pobrania_kursu`): moduł kursów bierze kurs z ostatniego dnia
roboczego poprzedzającego podany dzień, więc podanie pierwszego dnia
miesiąca wymagalności daje kurs z art. 10 ust. 1a ustawy o
przeciwdziałaniu nadmiernym opóźnieniom w transakcjach handlowych.
`wystaw` sprawdza, że data publikacji podanej tabeli jest dokładnie tym
dniem (`dzien_kursu_wezwania`).

Dokument powstaje w dniu wystawienia: data wezwania i termin zapłaty
liczą się od niego, a odsetki tylko do dnia naliczenia.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from eliczydlo.bledy import FakturyError, NieprawidloweDaneError
from eliczydlo.core import plik_wyniku as core_plik_wyniku
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote, parsuj_kwote
from eliczydlo.core.plik_wyniku import zapisz_wpis_z_plikiem
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury import odtworz as faktury_odtworz
from eliczydlo.faktury import wezwanie
from eliczydlo.podatki.momenty import dzien_w_polsce
from eliczydlo.uslugi.wejscie import operacja

__all__ = [
    "ZALOZENIA_WEZWANIA",
    "PropozycjaWezwania",
    "WynikWezwania",
    "opis_propozycji",
    "opis_wyniku",
    "przygotuj",
    "sciezka_pliku",
    "wystaw",
]

#: Statusy faktury, po których wezwanie może powstać, i statusy korekty,
#: która je blokuje — ten sam predykat „faktura żyje w obrocie", co w
#: `bank.rozrachunki` i `uslugi.faktury` (szkic nie jest dokumentem
#: doręczonym dłużnikowi, odrzucona nie istnieje w obrocie).
_STATUSY_WEZWANIA = ("przyjeta", "wyslana", "offline")

#: Domyślny termin zapłaty z wezwania, w dniach od dnia wystawienia.
#: Wezwanie ustala swój termin; ustawa żadnego nie narzuca.
TERMIN_DNI_DOMYSLNE = 7

#: Założenia, których program nie stwierdza z faktury. Od nich zależy
#: stopa i to, czy ustawa w ogóle się stosuje:
#: podmiot publiczny i podmiot leczniczy mają inne obwieszczenie, a
#: wspólnota mieszkaniowa czy fundacja z NIP nie jest przedsiębiorcą
#: (art. 2). Wystawiający potwierdza je przed każdym wezwaniem.
ZALOZENIA_WEZWANIA: tuple[str, ...] = (
    "dłużnik jest przedsiębiorcą (art. 2 ustawy), a nie wspólnotą, fundacją "
    "ani innym podmiotem spoza tej ustawy",
    "dłużnik nie jest podmiotem publicznym ani podmiotem leczniczym "
    "(dla podmiotu publicznego leczniczego obwieszczenie podaje inną stopę, pkt 1)",
    "wierzyciel spełnił swoje świadczenie (art. 7 ust. 1 ustawy)",
)


@dataclass(frozen=True)
class PropozycjaWezwania:
    """Wyliczenie bez żadnego zapisu: kwoty, okresy odsetek, próg
    rekompensaty i dzień, którego kurs trzeba pobrać. Człowiek zatwierdza
    (albo nie) rekompensatę, kurs i założenia, dopiero potem powstaje
    dokument."""

    faktura_id: int
    numer: str
    nabywca_nazwa: str
    nabywca_nip: str
    zaleglosc: Decimal
    termin_platnosci: date
    na_dzien: date
    odsetki: wezwanie.Odsetki
    rekompensata_euro: Decimal
    rekompensata_prog: str
    #: Pierwszy dzień miesiąca wymagalności — `na_dzien` dla modułu
    #: kursów NBP (patrz docstring modułu).
    dzien_pobrania_kursu: date
    #: Dzień publikacji tabeli NBP, z której ma pochodzić kurs (art. 10 ust. 1a);
    #: wystawiający podaje go przy wystawieniu.
    dzien_publikacji_kursu: date
    rachunek: str | None
    rachunek_bank: str | None
    #: Uwagi o fakturze, które człowiek widzi przed wystawieniem (np.
    #: brak numeru KSeF). Nie blokują wezwania.
    ostrzezenia: tuple[str, ...] = ()
    #: Założenia, które wystawiający potwierdza przed wystawieniem.
    zalozenia: tuple[str, ...] = ZALOZENIA_WEZWANIA


@dataclass(frozen=True)
class WynikWezwania:
    """Zapisany PDF i jego liczby; kurs rekompensaty (gdy był) z numerem
    tabeli i datą publikacji, żeby źródło kursu było czytelne po latach."""

    sciezka: Path
    faktura_id: int
    numer: str
    zaleglosc: Decimal
    odsetki: Decimal
    rekompensata: Decimal | None
    razem: Decimal
    kurs: str | None
    kurs_tabela: str | None
    kurs_dzien: date | None
    termin_zaplaty: date
    wczesniejsze_tego_dnia: int = 0

    @property
    def zdanie_o_wczesniejszych(self) -> str | None:
        """Zdanie o wcześniejszych wezwaniach za tę fakturę z tego dnia. Konsola, okno i strona biorą je stąd."""
        if not self.wczesniejsze_tego_dnia:
            return None
        return (
            "Za tę fakturę z tego dnia są już wcześniejsze wezwania ("
            f"{self.wczesniejsze_tego_dnia}); ich pliki zostają bez zmian."
        )


@dataclass(frozen=True)
class OstatnieWezwanie:
    """Ostatnie wystawione wezwanie faktury: dzień z wpisu dziennika i ścieżka do zapisanego PDF-u."""

    data: date
    sciezka: str


def ostatnie_wezwanie(conn: sqlite3.Connection, faktura_id: int) -> OstatnieWezwanie | None:
    """Najnowszy wpis `wezwanie_wystawiono` dla faktury (encja `wezwanie`). `None`, gdy wezwania nie wystawiono."""
    wiersz = conn.execute(
        "SELECT ts, dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'wezwanie_wystawiono' AND encja = 'wezwanie' AND encja_id = ? "
        "ORDER BY id DESC LIMIT 1",
        (faktura_id,),
    ).fetchone()
    if wiersz is None:
        return None
    # Dzień w czasie polskim: wpis zapisany po północy polskiego czasu ma w UTC jeszcze poprzedni dzień.
    return OstatnieWezwanie(data=dzien_w_polsce(wiersz[0]), sciezka=json.loads(wiersz[1])["sciezka"])


def _faktura_row(conn: sqlite3.Connection, faktura_id: int) -> sqlite3.Row:
    wiersz: sqlite3.Row | None = conn.execute(
        "SELECT id, numer, status, brutto, nr_ksef, waluta FROM faktura_sprzedazy WHERE id = ?",
        (faktura_id,),
    ).fetchone()
    if wiersz is None:
        raise FakturyError(
            f"Nie ma faktury sprzedaży o identyfikatorze {faktura_id} — "
            "wezwanie powstaje tylko dla faktury z bazy.",
            kod="wezwanie.brak_faktury",
        )
    return wiersz


def _rachunek_do_zaplaty(
    conn: sqlite3.Connection, snapshot_iban: str | None, snapshot_bank: str | None
) -> tuple[str | None, str | None]:
    """Rachunek, na który wezwanie żąda zapłaty: zapisany na fakturze
    (snapshot z chwili wystawienia), a gdy faktura go nie niesie —
    aktualny rachunek domyślny z kartoteki. Wezwanie jest NOWYM
    dokumentem wierzyciela, nie przedrukiem faktury, więc może wskazać
    bieżący rachunek; tekst dokumentu podaje numer wprost, więc dłużnik
    zawsze widzi, na co płacić."""
    if snapshot_iban:
        return snapshot_iban, snapshot_bank
    wiersz = conn.execute(
        "SELECT iban, nazwa_banku FROM rachunek_bankowy "
        "WHERE wlasciciel_typ = 'wlasny' AND aktywny = 1 AND domyslny = 1"
    ).fetchone()
    if wiersz is None:
        return None, None
    return wiersz["iban"], wiersz["nazwa_banku"]


def _propozycja(
    conn: sqlite3.Connection,
    faktura_id: int,
    na_dzien: date,
) -> tuple[faktury_odtworz.DaneFaktury, PropozycjaWezwania]:
    """Wspólna bramka `przygotuj` i `wystaw`: wszystkie odmowy PRZED
    jakimkolwiek zapisem (reguła twarda 8). Zwraca dane odtworzonej
    faktury, żeby `wystaw` nie czytał dokumentu drugi raz."""
    # Wiersze czytane po nazwach kolumn, jak w `bank.rozrachunki`.
    conn.row_factory = sqlite3.Row
    wiersz = _faktura_row(conn, faktura_id)
    if wiersz["brutto"] is None:
        raise FakturyError(
            f"Faktura {wiersz['numer']} nie ma zapisanej kwoty brutto — "
            "wezwanie bez kwoty zaległości nie powstanie.",
            kod="wezwanie.brak_kwoty",
        )
    if wiersz["waluta"] != "PLN":
        # Wezwanie żąda złotych. Kwota w walucie obcej nie ma w programie przeliczenia na złote dla wezwania,
        # więc odmowa przed PDF: zaległość w euro podana jako złotówki byłaby nieprawdziwa.
        raise FakturyError(
            f"Faktura {wiersz['numer']} jest w walucie {wiersz['waluta']}. Wezwanie żąda zapłaty w złotych, a program "
            "nie przelicza kwoty w walucie obcej na złote w wezwaniu. Wezwanie w tej walucie trzeba napisać poza programem.",
            kod="wezwanie.waluta",
        )
    if wiersz["status"] not in _STATUSY_WEZWANIA:
        raise FakturyError(
            f"Faktura {wiersz['numer']} ma status „{wiersz['status']}” — "
            "wezwanie powstaje dla faktury przyjętej, wysłanej albo zapisanej "
            "offline, czyli takiej, która wyszła do dłużnika.",
            kod="wezwanie.status",
        )
    # Wpłata rozdzielona na kilka faktur (`wyciag_pozycja_przypisanie`) też jest zapłatą tej faktury,
    # choć FK na pozycji wyciągu zostaje NULL.
    wplata = conn.execute(
        "SELECT 1 FROM wyciag_pozycja WHERE faktura_sprzedazy_id = ? "
        "UNION ALL SELECT 1 FROM wyciag_pozycja_przypisanie WHERE faktura_sprzedazy_id = ? LIMIT 1",
        (faktura_id, faktura_id),
    ).fetchone()
    if wplata is not None:
        raise FakturyError(
            f"Faktura {wiersz['numer']} ma zarejestrowaną wpłatę w wyciągu "
            "bankowym — wezwanie dla opłaconej faktury nie powstanie. "
            "Rozliczenie nadpłaty albo częściowej wpłaty to droga "
            "rozrachunków, nie wezwania.",
            kod="wezwanie.oplacona",
        )
    # Zapłata poza wyciągiem: gotówka przy metodzie kasowej albo rozliczenie rozrachunku zapisem spoza
    # faktury (gotówka, kompensata). Nie liczą się: rozliczenie zaliczek ROZ (część faktury, a nie zapłata),
    # storno (zdejmuje rozrachunek bez wpłaty) i rozrachunek dekretu stornowanego (jego zapisy są już
    # odwrócone, a ponowny dekret otwiera nowy rozrachunek).
    poza_wyciagiem = conn.execute(
        "SELECT 1 FROM vat_kasowy_zaplata WHERE faktura_sprzedazy_id = ? "
        "UNION ALL SELECT 1 FROM rozliczenie_rozrachunku AS rr "
        "JOIN rozrachunek AS r ON r.id = rr.rozrachunek_id JOIN zapis AS z ON z.id = r.zapis_id "
        "JOIN dekret AS d ON d.id = z.dekret_id JOIN dokument AS dok ON dok.id = d.dokument_id "
        "JOIN zapis AS zr ON zr.id = rr.zapis_id JOIN dekret AS dr ON dr.id = zr.dekret_id "
        "WHERE dok.encja_typ = 'faktura_sprzedazy' AND dok.encja_id = ? "
        "AND d.status <> 'stornowany' AND dr.storno_do_dekretu_id IS NULL "
        "AND dr.id NOT IN (SELECT dekret_id FROM dekret_pomocniczy_faktury "
        "WHERE rola = 'rozliczenie_zaliczek') LIMIT 1",
        (faktura_id, faktura_id),
    ).fetchone()
    if poza_wyciagiem is not None:
        raise FakturyError(
            f"Faktura {wiersz['numer']} ma zapisaną zapłatę poza wyciągiem (gotówka, kompensata albo wpis metody "
            "kasowej), więc wezwanie na całą kwotę byłoby nieprawdziwe i nie powstanie.",
            kod="wezwanie.oplacona",
        )
    # Korekta w obrocie zmienia kwotę, od której liczy się zaległość, a
    # program nie przelicza zaległości po korekcie:
    # kwota z faktury pierwotnej byłaby wtedy nieprawdziwa, więc odmowa.
    korekta = conn.execute(
        "SELECT numer, status FROM faktura_sprzedazy "
        "WHERE koryguje_fakture_id = ? AND status IN "
        f"({','.join('?' * len(_STATUSY_WEZWANIA))}) "
        "ORDER BY id LIMIT 1",
        (faktura_id, *_STATUSY_WEZWANIA),
    ).fetchone()
    if korekta is not None:
        raise FakturyError(
            f"Faktura {wiersz['numer']} ma korektę {korekta['numer']} w statusie "
            f"„{korekta['status']}”. Zaległość po korekcie program nie przelicza, "
            "a kwota z faktury pierwotnej byłaby nieprawdziwa, więc wezwanie nie "
            "powstanie. Wezwanie powstanie dla stanu po korekcie, dopiero po jej "
            "obsłudze.",
            kod="wezwanie.skorygowana",
        )
    dane = faktury_odtworz.odtworz_z_bazy(conn, faktura_id)
    if dane.korekta is not None:
        raise FakturyError(
            f"Faktura {wiersz['numer']} jest fakturą korygującą — wezwanie "
            "powstaje dla faktury podstawowej.",
            kod="wezwanie.korekta",
        )
    if dane.nabywca.rodzaj_id != "nip" or not dane.nabywca.nip.strip():
        # Odmowa obejmuje każdego nabywcę bez polskiego NIP, także z numerem VAT UE albo
        # innym identyfikatorem: program nie czyta z dokumentu identyfikatora zagranicznego,
        # więc nie ustali, czy taki nabywca jest przedsiębiorcą.
        raise FakturyError(
            "Nabywca nie ma polskiego NIP. Program nie stwierdzi statusu przedsiębiorcy po "
            "numerze zagranicznym, więc wezwanie z odsetkami napisz poza programem.",
            kod="wezwanie.brak_nip",
        )
    if dane.termin_platnosci is None:
        raise FakturyError(
            f"Faktura {wiersz['numer']} nie ma terminu płatności w swoim "
            "dokumencie XML FA(3). Dzień wymagalności odsetek pochodzi z "
            "dokumentu, nie z domyślnych 14 dni — bez terminu wezwanie nie "
            "powstanie.",
            kod="wezwanie.brak_terminu",
        )
    if na_dzien > date.today():
        raise NieprawidloweDaneError(
            f"Dzień naliczenia {na_dzien.isoformat()} jest z przyszłości — "
            "odsetki liczy się do dnia, który już nastał."
        )
    if na_dzien < wezwanie.wymagalnosc(dane.termin_platnosci):
        raise FakturyError(
            f"Faktura {wiersz['numer']} nie jest jeszcze po terminie "
            f"(termin płatności {dane.termin_platnosci.isoformat()}, dzień "
            f"naliczenia {na_dzien.isoformat()}) — wezwanie przed terminem "
            "płatności nie powstanie.",
            kod="wezwanie.przed_terminem",
        )
    rachunek, rachunek_bank = _rachunek_do_zaplaty(
        conn, dane.rachunek_iban, dane.rachunek_bank
    )
    if not rachunek:
        raise FakturyError(
            f"Faktura {wiersz['numer']} nie ma zapisanego rachunku do zapłaty "
            "i kartoteka nie ma rachunku domyślnego — wezwanie bez rachunku, "
            "na który dłużnik ma zapłacić, nie powstanie.",
            kod="wezwanie.brak_rachunku",
        )
    ostrzezenia: list[str] = []
    if not wiersz["nr_ksef"]:
        ostrzezenia.append(
            f"Faktura {wiersz['numer']} nie ma numeru KSeF (status "
            f"„{wiersz['status']}”), więc program nie wie, czy dotarła do nabywcy. "
            "Przed wystawieniem sprawdź, czy i kiedy faktura została doręczona."
        )
    zaleglosc = Decimal(str(wiersz["brutto"]))
    euro, prog = wezwanie.rekompensata_euro(zaleglosc)
    propozycja = PropozycjaWezwania(
        faktura_id=faktura_id,
        numer=wiersz["numer"],
        nabywca_nazwa=dane.nabywca.nazwa,
        nabywca_nip=dane.nabywca.nip,
        zaleglosc=zaleglosc,
        termin_platnosci=dane.termin_platnosci,
        na_dzien=na_dzien,
        odsetki=wezwanie.odsetki_handlowe(
            zaleglosc, dane.termin_platnosci, na_dzien
        ),
        rekompensata_euro=euro,
        rekompensata_prog=prog,
        dzien_pobrania_kursu=wezwanie.dzien_pobrania_kursu(dane.termin_platnosci),
        dzien_publikacji_kursu=wezwanie.dzien_kursu_wezwania(dane.termin_platnosci),
        rachunek=rachunek,
        rachunek_bank=rachunek_bank,
        ostrzezenia=tuple(ostrzezenia),
    )
    return dane, propozycja


def przygotuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    na_dzien: date | None = None,
    *,
    kontekst: Kontekst,
) -> PropozycjaWezwania:
    """Wyliczenie wezwania bez żadnego zapisu: odsetki, próg rekompensaty
    i dzień pobrania kursu NBP. Czysty odczyt — kurs sam NIE jest tu
    pobierany (sieć tylko na polecenie), ani nie wpisywany do dokumentów.
    Bez `na_dzien` liczy na dziś."""
    # `cfg` i `kontekst` jak w innych odczytach usług: jednolita sygnatura;
    # PDF i baza dostają je dopiero przy `wystaw`. Bez `operacja`: odczyt
    # niczego nie zapisuje i nie stempluje dziennika.
    del cfg, kontekst
    _, propozycja = _propozycja(conn, faktura_id, na_dzien or date.today())
    return propozycja


def _zajety(conn: sqlite3.Connection, cel: Path) -> bool:
    """Miejsce zajęte przez wezwanie: plik na dysku albo zapis czekający w `plik_oczekujacy`
    (bajty jeszcze nie trafiły na dysk, a wpis dziennika już istnieje)."""
    return cel.exists() or core_plik_wyniku.zalegly_zapis(conn, cel)


def _pierwsza_wolna_sciezka(conn: sqlite3.Connection, domyslna: Path) -> tuple[Path, int]:
    """Pierwsza wolna nazwa `<...>.pdf`, potem `<...>-2.pdf`, `-3.pdf` itd. Zwraca też liczbę
    wcześniejszych wezwań za tę fakturę z tego dnia (zajętych nazw przed wolną)."""
    if not _zajety(conn, domyslna):
        return domyslna, 0
    numer = 2
    while True:
        kandydat = domyslna.with_name(f"{domyslna.stem}-{numer}{domyslna.suffix}")
        if not _zajety(conn, kandydat):
            return kandydat, numer - 1
        numer += 1


def sciezka_pliku(cfg: Konfiguracja, numer: str, dzien_wystawienia: date) -> Path:
    """Miejsce dokumentu: `20_BIEZACE/<rok>/wezwania/<numer>-wezwanie-
    <data>.pdf`, gdzie data to dzień wystawienia — szuflada dokumentów
    roku, poza gitem (jak wydruk KPiR). Ukośniki w numerze faktury idą do
    podkreślników, jak w pliku XML faktury."""
    return (
        cfg.sciezka("biezace")
        / str(dzien_wystawienia.year)
        / "wezwania"
        / f"{numer.replace('/', '_')}-wezwanie-{dzien_wystawienia.isoformat()}.pdf"
    )


def _parsuj_kurs_rekompensaty(
    kurs_tekst: str, tabela: str, data_kursu_tekst: str
) -> tuple[Decimal, str, date]:
    """Zatwierdzone dane kursu z formularza/polecenia: kurs jako liczba,
    numer tabeli i dzień publikacji. Każdy brak to odmowa PRZED
    liczeniem — rekompensata bez numeru tabeli nie da się później
    zweryfikować względem tab NBP."""
    if not kurs_tekst.strip():
        raise NieprawidloweDaneError(
            "Rekompensata wymaga kursu euro NBP — pole kursu jest puste. "
            "Pobierz kurs na polecenie i zatwierdź go, albo wpisz wartość "
            "z tabeli A NBP ręcznie."
        )
    kurs = parsuj_kwote(kurs_tekst)
    if kurs <= 0:
        raise NieprawidloweDaneError(
            f"Kurs euro {kurs_tekst!r} nie jest dodatni — przeliczenie "
            "rekompensaty nie ma sensu."
        )
    if not tabela.strip():
        raise NieprawidloweDaneError(
            "Rekompensata wymaga numeru tabeli NBP, z której pochodzi kurs — "
            "bez numeru tabela źródło kursu nie da się sprawdzić."
        )
    try:
        dzien = date.fromisoformat(data_kursu_tekst.strip())
    except ValueError as blad:
        raise NieprawidloweDaneError(
            f"Data kursu {data_kursu_tekst!r} nie ma formatu RRRR-MM-DD."
        ) from blad
    return kurs, tabela.strip(), dzien


def wystaw(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    na_dzien: date,
    dzien_wystawienia: date | None = None,
    z_rekompensata: bool = False,
    kurs_tekst: str = "",
    tabela: str = "",
    data_kursu_tekst: str = "",
    termin_dni: int = TERMIN_DNI_DOMYSLNE,
    zalozenia_potwierdzone: bool = False,
    sciezka: Path | None = None,
    kontekst: Kontekst,
) -> WynikWezwania:
    """Buduje i zapisuje wezwanie do zapłaty (PDF) oraz wpis
    `wezwanie_wystawiono` w dzienniku zdarzeń. Rekompensata wymaga
    ZATWIERDZONEGO kursu (wartość, numer tabeli, dzień publikacji) —
    tej funkcji kurs nie pobiera i sam go nie wymyśla. PDF powstaje w
    pliku roboczym obok celu. Wpis dziennika niesie jego SHA-256, a bajty czekają
    w bazie; plik na miejscu zapisuje `core.plik_wyniku` po commicie transakcji. `dzien_wystawienia` (bez niego dziś) to data dokumentu i
    początek liczenia terminu; `na_dzien` to dzień naliczenia odsetek.
    Odmowy idą przed jakikolwiek zapis."""
    if not zalozenia_potwierdzone:
        raise NieprawidloweDaneError(
            "Wezwanie wymaga potwierdzenia założeń, których program nie "
            "stwierdza z faktury: " + "; ".join(ZALOZENIA_WEZWANIA) + ". "
            "Potwierdź je przy wystawieniu."
        )
    if termin_dni < 1:
        raise NieprawidloweDaneError(
            "Termin zapłaty z wezwania liczy się w pełnych dniach od dnia "
            f"wystawienia i nie może być {termin_dni}."
        )
    wystawiono = dzien_wystawienia or date.today()
    kurs_rekompensaty: tuple[Decimal, str, date] | None = None
    if z_rekompensata:
        kurs_rekompensaty = _parsuj_kurs_rekompensaty(
            kurs_tekst, tabela, data_kursu_tekst
        )
    termin_zaplaty = wystawiono + timedelta(days=termin_dni)
    with operacja(conn, kontekst), transakcja(conn):
        dane, propozycja = _propozycja(conn, faktura_id, na_dzien)
        rekompensata_zl: Decimal | None = None
        kurs: Decimal | None = None
        tabela_nbp: str | None = None
        dzien_kursu: date | None = None
        if kurs_rekompensaty is not None:
            kurs, tabela_nbp, dzien_kursu = kurs_rekompensaty
            if dane.termin_platnosci is None:
                # `_propozycja` odmawia wcześniej; ta gałąź zawęża typ dla mypy.
                raise FakturyError(
                    f"Faktura {propozycja.numer} nie ma terminu płatności.",
                    kod="wezwanie.brak_terminu",
                )
            wlasciwy = wezwanie.dzien_kursu_wezwania(dane.termin_platnosci)
            if dzien_kursu is None or dzien_kursu != wlasciwy:
                raise NieprawidloweDaneError(
                    f"Data publikacji tabeli NBP {dzien_kursu.isoformat()} nie jest "
                    "dniem z art. 10 ust. 1a dla tego wezwania: kurs trzeba wziąć "
                    "z tabeli A NBP z dnia "
                    f"{wlasciwy.isoformat()} (ostatni dzień roboczy miesiąca "
                    "poprzedzającego miesiąc wymagalności, czyli dnia po terminie "
                    f"płatności {dane.termin_platnosci.isoformat()})."
                )
            rekompensata_zl = wezwanie.rekompensata_zl(
                propozycja.rekompensata_euro, kurs
            )
        if sciezka is None:
            cel, wczesniejsze_tego_dnia = _pierwsza_wolna_sciezka(
                conn, sciezka_pliku(cfg, propozycja.numer, wystawiono)
            )
        else:
            cel, wczesniejsze_tego_dnia = sciezka, 0
            if _zajety(conn, cel):
                raise NieprawidloweDaneError(
                    f"Wezwanie za fakturę {propozycja.numer} z dnia "
                    f"{wystawiono.isoformat()} już jest w pliku {cel}. Program nie "
                    "nadpisuje dokumentu, który mógł wyjść do dłużnika: zmień dzień "
                    "wystawienia albo przenieś stary plik; zaległy zapis zapisz "
                    "poleceniem `eliczydlo plik ponow`."
                )
        dokument = wezwanie.DaneWezwania(
            wierzyciel_nazwa=dane.sprzedawca.nazwa,
            wierzyciel_nip=dane.sprzedawca.nip,
            wierzyciel_adres=wezwanie.adres(
                dane.sprzedawca.adres_l1, dane.sprzedawca.adres_l2
            ),
            dluznik_nazwa=dane.nabywca.nazwa,
            dluznik_nip=dane.nabywca.nip,
            dluznik_adres=wezwanie.adres(
                dane.nabywca.adres_l1, dane.nabywca.adres_l2
            ),
            numer_faktury=propozycja.numer,
            data_wystawienia=dane.data_wystawienia,
            termin_platnosci=propozycja.termin_platnosci,
            zaleglosc=propozycja.zaleglosc,
            odsetki=propozycja.odsetki,
            rekompensata=rekompensata_zl,
            rekompensata_euro=(
                propozycja.rekompensata_euro if kurs_rekompensaty else None
            ),
            rekompensata_prog=(
                propozycja.rekompensata_prog if kurs_rekompensaty else None
            ),
            kurs=kurs,
            kurs_tabela=tabela_nbp,
            kurs_dzien=dzien_kursu,
            termin_zaplaty=termin_zaplaty,
            data_wezwania=wystawiono,
            miejsce=dane.miejsce_wystawienia,
            rachunek=propozycja.rachunek,
            rachunek_bank=propozycja.rachunek_bank,
        )
        przygotowany = cel.with_name(cel.name + ".przygotowany")
        wezwanie.zbuduj_pdf(dokument, przygotowany)
        try:
            bajty = przygotowany.read_bytes()
        finally:
            with contextlib.suppress(OSError):
                przygotowany.unlink(missing_ok=True)
        sha256 = hashlib.sha256(bajty).hexdigest()
        zapisz_wpis_z_plikiem(
            conn,
            operacja="wezwanie_wystawiono",
            encja="wezwanie",
            sciezka=cel,
            bajty=bajty,
            encja_id=faktura_id,
            dane_po={
                "numer_faktury": propozycja.numer,
                "nabywca": propozycja.nabywca_nazwa,
                "nabywca_nip": propozycja.nabywca_nip,
                "zaleglosc": str(propozycja.zaleglosc),
                "odsetki": str(propozycja.odsetki.suma),
                "od_do": (
                    f"{propozycja.odsetki.od.isoformat()}"
                    f"..{propozycja.odsetki.do.isoformat()}"
                ),
                "rekompensata": (
                    "" if rekompensata_zl is None else str(rekompensata_zl)
                ),
                "kurs": "" if kurs is None else str(kurs),
                "kurs_tabela": tabela_nbp or "",
                "kurs_dzien": dzien_kursu.isoformat() if dzien_kursu else "",
                "data_wezwania": wystawiono.isoformat(),
                "termin_zaplaty": termin_zaplaty.isoformat(),
                "sciezka": str(cel),
                "sha256_pdf": sha256,
            },
        )
    return WynikWezwania(
        sciezka=cel,
        faktura_id=faktura_id,
        numer=propozycja.numer,
        zaleglosc=propozycja.zaleglosc,
        odsetki=propozycja.odsetki.suma,
        rekompensata=rekompensata_zl,
        razem=dokument.razem,
        kurs=None if kurs is None else str(kurs).replace(".", ","),
        kurs_tabela=tabela_nbp,
        kurs_dzien=dzien_kursu,
        termin_zaplaty=termin_zaplaty,
        wczesniejsze_tego_dnia=wczesniejsze_tego_dnia,
    )


def opis_wyniku(wynik: WynikWezwania) -> str:
    """Tekst po zapisie, ten sam dla konsoli, okna i strony (bez końcowego
    znaku nowej linii)."""
    linie = [
        f"Wystawiono wezwanie do zapłaty za fakturę {wynik.numer}.",
        f"Zaległość główna: {formatuj_kwote(wynik.zaleglosc)} zł, "
        f"odsetki: {formatuj_kwote(wynik.odsetki)} zł.",
        (
            f"Rekompensata: {formatuj_kwote(wynik.rekompensata)} zł "
            f"(kurs {wynik.kurs}, tabela {wynik.kurs_tabela} z dnia "
            f"{wynik.kurs_dzien.isoformat() if wynik.kurs_dzien else ''})."
            if wynik.rekompensata is not None
            else "Bez rekompensaty za koszty odzyskiwania należności."
        ),
        f"Razem do zapłaty: {formatuj_kwote(wynik.razem)} zł, termin "
        f"{wynik.termin_zaplaty.isoformat()}.",
        f"Zapisano: {wynik.sciezka}",
        "Dowód: wpis wezwanie_wystawiono w dzienniku zdarzeń.",
    ]
    if wynik.zdanie_o_wczesniejszych is not None:
        linie.insert(-2, wynik.zdanie_o_wczesniejszych)
    return "\n".join(linie)


def opis_propozycji(propozycja: PropozycjaWezwania) -> str:
    """Tekst wyliczenia dla człowieka: konsola go wypisuje, okno i
    strona pokazują w dialogu/na karcie przed wystawieniem dokumentu.
    Dalej są założenia do potwierdzenia i ostrzeżenia, a na końcu
    polecenia pobrania kursu (sieć tylko na polecenie) i wystawienia."""
    linie = [
        f"Wezwanie do zapłaty za fakturę {propozycja.numer} "
        f"({propozycja.nabywca_nazwa}, NIP {propozycja.nabywca_nip}).",
        f"Zaległość główna: {formatuj_kwote(propozycja.zaleglosc)} zł, "
        f"termin płatności {propozycja.termin_platnosci.isoformat()}, "
        f"naliczenie na {propozycja.na_dzien.isoformat()}.",
        f"Odsetki ustawowe za opóźnienie w transakcjach handlowych: "
        f"{formatuj_kwote(propozycja.odsetki.suma)} zł "
        f"({propozycja.odsetki.dni} dni):",
    ]
    for okres in propozycja.odsetki.okresy:
        linie.append(
            f"  {okres.od.isoformat()} do {okres.do.isoformat()} "
            f"({okres.dni} dni, stopa {okres.stopa_procent} "
            f"rocznie): {formatuj_kwote(okres.kwota)} zł"
        )
    linie.append(
        f"Rekompensata za koszty odzyskiwania należności (art. 10): "
        f"{int(propozycja.rekompensata_euro)} euro "
        f"({propozycja.rekompensata_prog}); kwota w złotych powstanie "
        "po przeliczeniu kursem NBP z ostatniego dnia roboczego miesiąca "
        "poprzedzającego miesiąc wymagalności (art. 10 ust. 1a)."
    )
    for ostrzezenie in propozycja.ostrzezenia:
        linie.append(f"Uwaga: {ostrzezenie}")
    linie.append("Założenia do potwierdzenia przed wystawieniem (program ich z faktury nie stwierdza):")
    linie.extend(f"  - {zalozenie}" for zalozenie in propozycja.zalozenia)
    linie.append(
        f"Kurs do pobrania: dzień {propozycja.dzien_pobrania_kursu.isoformat()} "
        "— `python -m eliczydlo kurs nbp EUR "
        f"--data {propozycja.dzien_pobrania_kursu.isoformat()}` "
        "(pobranie tylko na polecenie; kurs zostaje propozycją do "
        "zatwierdzenia). Tabela, z której pochodzi kurs, ma dzień publikacji "
        f"{propozycja.dzien_publikacji_kursu.isoformat()}; ten dzień podaje "
        "się przy wystawieniu jako --data-kursu."
    )
    linie.append(
        f"Wystawienie: `python -m eliczydlo faktury wezwanie-wystaw "
        f"--faktura {propozycja.numer} --na-dzien "
        f"{propozycja.na_dzien.isoformat()}` "
        "(+ --rekompensata --kurs --tabela --data-kursu, gdy rekompensata "
        "ma być w wezwaniu). Flagę --potwierdzam-zalozenia dodaje człowiek "
        "po przeczytaniu założeń powyżej; samo polecenie jej nie zawiera."
    )
    return "\n".join(linie)
