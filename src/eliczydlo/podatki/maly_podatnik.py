"""Status małego podatnika z limitem w euro: jedna funkcja dla PIT i VAT.

Art. 5a pkt 20 ustawy o PIT i art. 2 pkt 25 lit. a ustawy o VAT liczą limit tak samo:
2 000 000 euro przeliczone kursem NBP z pierwszego dnia roboczego października roku
poprzedzającego rok podatkowy, w zaokrągleniu do 1000 zł. Status dotyczy roku R, a przychód
(sprzedaż wraz z podatkiem) jest z roku R-1. Różni się tylko klucz reguły w euro, więc
`czy_maly_podatnik` bierze go jako argument, a nie jako dwie osobne funkcje.

Kurs NIE jest pobierany w czasie liczenia: człowiek potwierdza go poleceniem (sieć tylko
na polecenie, `uslugi.maly_podatnik`), a zapis leży w `maly_podatnik_kurs`. Brak zapisu to
odmowa, bez domyślnego kursu.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import dziennik as core_dziennik
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kursy.nbp import przelicz_euro
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki.cit import pierwszy_dzien_roboczy

OPERACJA_KURS_MALEGO = "kurs_maly_podatnik"
OPERACJA_PRZYCHOD_MALEGO = "przychod_maly_podatnik"
ENCJA_ROK = "rok_podatkowy"

#: Kolumny rejestru sprzedaży z podstawą netto i kwotą VAT (pary 5 %, 8 %, 23 %) oraz
#: kolumny bez VAT. Te same podstawy liczy zwolnienie podmiotowe (`uslugi.zwolnienie_vat`);
#: tu sumuje się je razem z VAT, bo limit art. 2 pkt 25 mówi o wartości sprzedaży wraz z podatkiem.
_KOLUMNY_SPRZEDAZY_BRUTTO = (
    "k_10",
    "k_13",
    "k_15",
    "k_16",
    "k_17",
    "k_18",
    "k_19",
    "k_20",
    "k_21",
    "k_22",
)


@dataclass(frozen=True)
class KursMalego:
    rok: int
    dzien_kursu: date
    kurs: Decimal
    tabela: str
    data_publikacji: date


def dzien_kursu(rok: int) -> date:
    """Pierwszy dzień roboczy października roku poprzedzającego rok podatkowy `rok`."""
    return pierwszy_dzien_roboczy(date(rok - 1, 10, 1))


def kurs_potwierdzony(conn: sqlite3.Connection, rok: int) -> KursMalego | None:
    """Ostatni kurs potwierdzony dla roku `rok` albo `None`. Czysty odczyt."""
    wiersz = conn.execute(
        "SELECT dzien_kursu, kurs, tabela, data_publikacji FROM maly_podatnik_kurs WHERE rok = ?",
        (rok,),
    ).fetchone()
    if wiersz is None:
        return None
    return KursMalego(
        rok=rok,
        dzien_kursu=date.fromisoformat(wiersz[0]),
        kurs=Decimal(wiersz[1]),
        tabela=wiersz[2],
        data_publikacji=date.fromisoformat(wiersz[3]),
    )


def zapisz_kurs(
    conn: sqlite3.Connection,
    *,
    rok: int,
    kurs: Decimal,
    tabela: str,
    data_publikacji: date,
) -> KursMalego:
    """Zapisuje kurs na rok `rok` i wpis w dzienniku. Kurs musi być ogłoszony w dniu
    wskazanym przepisem: inny dzień nie liczy limitu (art. 5a pkt 20 PIT, art. 2 pkt 25 VAT)."""
    if kurs <= 0:
        raise NieprawidloweDaneError(
            f"Kurs {kurs} nie jest dodatni. Bez kursu nie da się przeliczyć limitu "
            "małego podatnika na złote, więc potwierdzenie nie zostaje zapisane.",
            kod="podatki.maly_podatnik_kurs_nieprawidlowy",
        )
    dzien = dzien_kursu(rok)
    if data_publikacji != dzien:
        raise NieprawidloweDaneError(
            f"Kurs z tabeli ogłoszonej {data_publikacji.isoformat()} nie nadaje się na rok "
            f"{rok}: przepis wskazuje kurs z dnia {dzien.isoformat()} (pierwszy dzień roboczy "
            "października roku poprzedzającego). Nic nie zostało zapisane.",
            kod="podatki.maly_podatnik_zly_dzien_kursu",
        )
    with transakcja(conn):
        conn.execute(
            "INSERT INTO maly_podatnik_kurs (rok, dzien_kursu, kurs, tabela, data_publikacji) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (rok) DO UPDATE SET dzien_kursu = excluded.dzien_kursu, "
            "kurs = excluded.kurs, tabela = excluded.tabela, "
            "data_publikacji = excluded.data_publikacji, wpisano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')",
            (rok, dzien.isoformat(), str(kurs), tabela, data_publikacji.isoformat()),
        )
        core_dziennik.zapisz(
            conn,
            operacja=OPERACJA_KURS_MALEGO,
            encja=ENCJA_ROK,
            encja_id=rok,
            dane_po={
                "dzien_kursu": dzien.isoformat(),
                "kurs": str(kurs),
                "tabela": tabela,
                "data_publikacji": data_publikacji.isoformat(),
            },
        )
    zapisany = kurs_potwierdzony(conn, rok)
    assert zapisany is not None
    return zapisany


def ma_dane_za_rok(conn: sqlite3.Connection, rok: int) -> bool:
    """Czy baza ma ewidencję przychodu za `rok`: KPiR, zamknięcie roku albo rejestr VAT. Ewidencja wchodzi do
    limitu obok potwierdzenia człowieka (`przychod_roku`); przy zapisie potwierdzenie nie może być od niej niższe."""
    wiersz = conn.execute(
        "SELECT 1 FROM kpir_wpis WHERE rok = ? "
        "UNION ALL SELECT 1 FROM zamkniecie_roku WHERE rok = ? "
        "UNION ALL SELECT 1 FROM rejestr_vat_sprzedaz WHERE okres LIKE ? "
        "UNION ALL SELECT 1 FROM rejestr_vat_raport_kasy WHERE okres LIKE ? LIMIT 1",
        (rok, rok, f"{rok:04d}-%", f"{rok:04d}-%"),
    ).fetchone()
    return wiersz is not None


def przychod_potwierdzony(conn: sqlite3.Connection, rok: int) -> Decimal | None:
    """Przychód roku `rok` potwierdzony przez człowieka albo `None`. Czysty odczyt."""
    wiersz = conn.execute("SELECT kwota FROM maly_podatnik_przychod WHERE rok = ?", (rok,)).fetchone()
    return None if wiersz is None else Decimal(wiersz[0])


ZRODLO_EWIDENCJA = "ewidencja"
ZRODLO_WPIS = "wpis_reczny"


@dataclass(frozen=True)
class PrzychodRoku:
    """Przychód roku z obu źródeł. Do limitu liczy się większa z kwot: ewidencja albo potwierdzenie człowieka."""

    rok: int
    ewidencja: Decimal | None
    potwierdzony: Decimal | None

    @property
    def kwota(self) -> Decimal | None:
        """Przychód do limitu albo `None`, gdy nie ma ani ewidencji, ani potwierdzenia."""
        if self.ewidencja is None:
            return self.potwierdzony
        if self.potwierdzony is None:
            return self.ewidencja
        return max(self.ewidencja, self.potwierdzony)

    @property
    def zrodlo(self) -> str | None:
        """Skąd pochodzi `kwota`. Przy równych kwotach ewidencja, bo ją program zna z dokumentów."""
        kwota = self.kwota
        if kwota is None:
            return None
        if self.ewidencja is not None and self.ewidencja == kwota:
            return ZRODLO_EWIDENCJA
        return ZRODLO_WPIS


def zrodlo_zdaniem(zrodlo: str) -> str:
    """Źródło przychodu w zdaniu dla człowieka. Odmowa i odczyt biorą to brzmienie stąd, więc są zgodne."""
    if zrodlo == ZRODLO_EWIDENCJA:
        return "ewidencji (KPiR, zamknięcie roku albo rejestr VAT)"
    return "wpisu ręcznego (potwierdzenia kwotą)"


def przychod_kpir_roku(conn: sqlite3.Connection, rok: int) -> Decimal:
    """Suma kolumny 11 KPiR za `rok`, czyli przychód bez VAT. Miesiące RRRR-MM sortują się tekstowo, więc zakres to rok."""
    rows = conn.execute(
        "SELECT kol11_razem_przychod FROM kpir_wpis WHERE miesiac BETWEEN ? AND ?",
        (f"{rok:04d}-01", f"{rok:04d}-12"),
    ).fetchall()
    return sum((Decimal(r[0]) for r in rows), Decimal("0"))


def przychod_z_ewidencji(conn: sqlite3.Connection, rok: int) -> Decimal | None:
    """Przychód roku `rok` z ewidencji (KPiR, zamknięcie roku albo rejestr VAT) wchodzący do limitu małego
    podatnika PIT (art. 5a pkt 20 ustawy o PIT): wartość sprzedaży wraz z należnym VAT. Podatnik zwolniony z VAT ma
    ją w KPiR (bez VAT). Podatnik czynny w VAT ma sprzedaż brutto w rejestrze sprzedaży i raportach kasy; KPiR jest
    w tym przypadku netto. Brutto z rejestru jest dokładne, gdy rejestr obejmuje cały rok, a gdy go brakuje, netto
    z KPiR daje dolną granicę, więc bierze się większą z tych dwóch kwot. `None`, gdy baza nie ma ewidencji za `rok`."""
    if not ma_dane_za_rok(conn, rok):
        return None
    try:
        profil = podatki_profil.obowiazujacy(conn, date(rok, 12, 31))
    except PodatkiError as blad:
        if blad.kod != "podatki.brak_profilu":
            raise
        # Bez profilu na koniec roku nie wiadomo, czy do limitu wchodzi sprzedaż brutto z VAT, czy KPiR netto.
        # Odmowa z powodem zamiast surowego kodu profilu: każde wywołanie (bramka, odczyt, zapis) dostaje to samo zdanie.
        raise PodatkiError(
            f"Jest ewidencja za {rok} r., ale program nie zna profilu podatkowego na 31.12.{rok}, więc nie wie, "
            f"czy przychód za {rok} r. do limitu małego podatnika liczy się z VAT (rejestr sprzedaży) czy bez VAT "
            "(KPiR). Program nie zgaduje. Uzupełnij profil obejmujący "
            f"31.12.{rok} w kartotece („Profile podatkowe”).",
            kod="podatki.maly_podatnik_brak_profilu_roku",
        ) from blad
    kpir = przychod_kpir_roku(conn, rok)
    if profil.status_vat == "zwolniony":
        return kpir
    return max(obrot_sprzedazy_vat_roku(conn, rok), kpir)


def przychod_roku(conn: sqlite3.Connection, rok: int) -> PrzychodRoku:
    """Przychód roku `rok` z obu źródeł. Czysty odczyt: próg, odmowa zaliczek, odmowa zapisu i odczyt zdaniem
    liczą go tą samą funkcją."""
    return PrzychodRoku(
        rok=rok,
        ewidencja=przychod_z_ewidencji(conn, rok),
        potwierdzony=przychod_potwierdzony(conn, rok),
    )


def zapisz_przychod(conn: sqlite3.Connection, *, rok: int, kwota: Decimal) -> Decimal:
    """Zapisuje przychód roku `rok` potwierdzony przez człowieka, wraz z należnym VAT (art. 5a pkt 20 PIT),
    i wpis w dzienniku. Odmawia, gdy kwota jest ujemna albo nieskończona, i gdy jest niższa od ewidencji za `rok`:
    do limitu wchodzi większa z kwot, więc potwierdzenie poniżej ewidencji byłoby sprzecznym zapisem tego samego
    przychodu. Potwierdzenie zawyżone da się obniżyć, ale nie poniżej ewidencji."""
    if not 2000 <= rok <= 2100:
        raise NieprawidloweDaneError(
            f"Rok {rok} nie jest rokiem przychodu do potwierdzenia. Nic nie zostało zapisane.",
            kod="podatki.maly_podatnik_przychod_rok",
        )
    if not kwota.is_finite() or kwota < 0:
        raise NieprawidloweDaneError(
            f"Przychód za {rok} r. nie może być ujemny ani nieskończony ({kwota}). Nic nie zostało zapisane.",
            kod="podatki.maly_podatnik_przychod_nieprawidlowy",
        )
    # Ujemne zero to zero bez znaku: kwota w bazie zaczyna się cyfrą (CHECK w migracji 0462).
    if kwota.is_zero():
        kwota = kwota.copy_abs()
    ewidencja = przychod_z_ewidencji(conn, rok)
    if ewidencja is not None and kwota < ewidencja:
        raise PodatkiError(
            f"Wpisana kwota {formatuj_kwote(kwota)} zł jest niższa od przychodu z ewidencji za {rok} r.: "
            f"{formatuj_kwote(ewidencja)} zł (KPiR, zamknięcie roku albo rejestr VAT). Ewidencja wchodzi do limitu, "
            "więc potwierdzenie nie może być od niej niższe. Nic nie zostało zapisane. Wpisz co najmniej "
            f"{formatuj_kwote(ewidencja)} zł; jeśli ewidencja jest błędna, popraw ją w KPiR albo w rejestrze.",
            kod="podatki.maly_podatnik_przychod_ponizej_ewidencji",
        )
    kwota_tekst = format(kwota, "f")
    with transakcja(conn):
        conn.execute(
            "INSERT INTO maly_podatnik_przychod (rok, kwota) VALUES (?, ?) "
            "ON CONFLICT (rok) DO UPDATE SET kwota = excluded.kwota, "
            "wpisano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')",
            (rok, kwota_tekst),
        )
        core_dziennik.zapisz(
            conn,
            operacja=OPERACJA_PRZYCHOD_MALEGO,
            encja=ENCJA_ROK,
            encja_id=rok,
            dane_po={"kwota": kwota_tekst},
        )
    zapisana = przychod_potwierdzony(conn, rok)
    assert zapisana is not None
    return zapisana


def limit_zl(conn: sqlite3.Connection, *, klucz: str, rok: int) -> Decimal:
    """Limit małego podatnika w złotych dla roku `rok`: kwota w euro z rejestru reguł
    przeliczona potwierdzonym kursem. Bez kursu odmawia, nie zgaduje."""
    kurs = kurs_potwierdzony(conn, rok)
    if kurs is None:
        raise PodatkiError(
            f"Brak potwierdzonego kursu euro na rok {rok}: limit małego podatnika liczy się "
            f"kursem NBP z dnia {dzien_kursu(rok).isoformat()}. Wpisz go poleceniem "
            "`maly-podatnik kurs zapisz` albo na ekranie „VAT i JPK”.",
            kod="podatki.maly_podatnik_brak_kursu",
        )
    limit_euro = rejestr_regul.wartosc(klucz, date(rok, 1, 1))
    return przelicz_euro(limit_euro, kurs.kurs)


def czy_maly_podatnik(
    conn: sqlite3.Connection,
    *,
    klucz: str,
    rok: int,
    obrot_roku_poprzedniego: Decimal,
) -> bool:
    """Czy podatnik jest małym podatnikiem w roku `rok` według limitu z klucza `klucz`.

    Wartość równa limitowi mieści się w limicie (przepis mówi „nie przekroczył”).
    Ujemny obrót to błąd danych, nie zero."""
    if obrot_roku_poprzedniego < 0:
        raise NieprawidloweDaneError(
            f"Obrót roku {rok - 1} wyszedł ujemny ({obrot_roku_poprzedniego}); status małego "
            "podatnika nie da się ustalić z takich danych.",
            kod="podatki.maly_podatnik_obrot_ujemny",
        )
    return obrot_roku_poprzedniego <= limit_zl(conn, klucz=klucz, rok=rok)


#: Opis limitu w komunikacie odmowy: każdy klucz ma inną podstawę i inną kwotę.
_OPIS_LIMITU_VAT: dict[str, str] = {
    rejestr_regul.MALY_PODATNIK_VAT_EURO: "limitu małego podatnika (2 000 000 euro, art. 2 pkt 25 lit. a ustawy o VAT)",
    rejestr_regul.MALY_PODATNIK_VAT_POSREDNIK_EURO: (
        "limitu pośrednika, agenta albo zleceniobiorcy (45 000 euro, art. 2 pkt 25 lit. b ustawy o VAT)"
    ),
    rejestr_regul.VAT_KWARTALNY_RYCZALT_SPOLKI_EURO: (
        "limitu kwartalnego VAT spółki na ryczałcie (4 000 000 euro, art. 99 ust. 3 pkt 2 ustawy o VAT)"
    ),
}


def klucz_limitu_vat(conn: sqlite3.Connection, *, rok: int) -> str:
    """Klucz limitu VAT za rok `rok`, wybrany po cesze podatnika, nie po kwocie.

    Spółka na ryczałcie od dochodów spółek (art. 28j CIT) rozlicza kwartalnie do 4 000 000 euro,
    więc jej limit jest wyższy od progu małego podatnika. Pośrednik z art. 2 pkt 25 lit. b ma
    próg 45 000 euro, a flagę wpisuje człowiek w profilu. Pozostali mają 2 000 000 euro.

    Ryczałt i flagę sprawdza się na 1 stycznia roku: zawiadomienie o kwartalnym rozliczaniu
    składa się przed pierwszym kwartałem, więc zmiana w trakcie roku nie zmienia odpowiedzi.
    Brak profilu to brak flagi, czyli próg standardowy, jak przed wyborem cech."""
    poczatek = date(rok, 1, 1)
    karta = podatki_cit.profil_lub_brak(conn, poczatek)
    if karta is not None and karta.status_podatnika == "ryczalt":
        return rejestr_regul.VAT_KWARTALNY_RYCZALT_SPOLKI_EURO
    try:
        profil = podatki_profil.obowiazujacy(conn, poczatek)
    except PodatkiError:
        profil = None
    if profil is not None and profil.posrednik_art2pkt25b:
        return rejestr_regul.MALY_PODATNIK_VAT_POSREDNIK_EURO
    return rejestr_regul.MALY_PODATNIK_VAT_EURO


def wymagaj_maly_podatnik_vat(
    conn: sqlite3.Connection, *, rok: int, od_dzialalnosci: date | None = None
) -> None:
    """Odmowa, gdy w roku `rok` podatnik nie może rozliczać VAT kwartalnie (JPK_V7K).

    Status ustala sprzedaż roku poprzedniego wobec limitu z `klucz_limitu_vat`. Zerowa sprzedaż
    mieści się w każdym dodatnim limicie, więc przy niej nie trzeba kursu (brak kursu nie blokuje
    podatnika bez obrotu). Przy każdej innej wartości kurs jest wymagany."""
    obrot = obrot_roku_poprzedniego_pewny(conn, rok=rok, od_dzialalnosci=od_dzialalnosci)
    if obrot == 0:
        return
    klucz = klucz_limitu_vat(conn, rok=rok)
    if not czy_maly_podatnik(conn, klucz=klucz, rok=rok, obrot_roku_poprzedniego=obrot):
        raise PodatkiError(
            f"Sprzedaż z VAT w {rok - 1} r. wynosi {obrot} zł, powyżej {_OPIS_LIMITU_VAT[klucz]} "
            f"na {rok} r., więc JPK_V7K (rozliczenie kwartalne) nie zostaje wygenerowany. "
            "Rozlicz za ten rok miesięcznie (JPK_V7M).",
            kod="jpk.v7k_nie_maly_podatnik",
        )


def wymagaj_sprzedazy_roku_w_limicie(conn: sqlite3.Connection, *, rok: int, do_miesiaca: int) -> None:
    """Odmowa, gdy sprzedaż roku `rok` od stycznia do miesiąca `do_miesiaca` włącznie przekracza limit VAT.

    Art. 99 ust. 5 ustawy o VAT: przekroczenie kwoty z art. 2 pkt 25 w pierwszym albo drugim miesiącu kwartału
    przenosi ten kwartał na deklaracje miesięczne, a w trzecim dopiero następny kwartał. Dlatego podaje się miesiąc
    drugi kwartału. Limit liczy się kursem roku (brak kursu to odmowa, nie zgadywanie), a przy zerowej sprzedaży kursu
    nie trzeba: każdy dodatni limit ją mieści.
    """
    obrot = obrot_sprzedazy_vat_okresow(conn, od=f"{rok:04d}-01", do=f"{rok:04d}-{do_miesiaca:02d}")
    if obrot == 0:
        return
    klucz = klucz_limitu_vat(conn, rok=rok)
    if obrot > limit_zl(conn, klucz=klucz, rok=rok):
        raise PodatkiError(
            f"Sprzedaż z VAT w {rok} r. do {rok}-{do_miesiaca:02d} wynosi {obrot} zł, powyżej "
            f"{_OPIS_LIMITU_VAT[klucz]} na {rok} r. (art. 99 ust. 5 ustawy o VAT), więc JPK_V7K za ten kwartał "
            "nie zostaje wygenerowany. Rozlicz okresy miesięcznie (JPK_V7M).",
            kod="jpk.v7k_sprzedaz_roku_powyzej_limitu",
        )


def obrot_roku_poprzedniego_pewny(
    conn: sqlite3.Connection, *, rok: int, od_dzialalnosci: date | None = None
) -> Decimal:
    """Sprzedaż VAT za `rok - 1` do progu małego podatnika. Zero bez ewidencji odmawia (C076#9).

    Zero przyjmuje się tylko wtedy, gdy program prowadził ewidencję za `rok - 1` (wiersz w rejestrze
    sprzedaży albo w raporcie kasy). Działalność rozpoczęta przed `rok` bez ewidencji daje pusty rejestr,
    który nie odróżnia zerowej sprzedaży od brakujących danych, więc program nie zgaduje. Działalność
    rozpoczęta w roku `rok` zero za `rok - 1` zna naturalnie. Start bierze się z konfiguracji albo z profilu.

    Zero potwierdzone przez podatnika (`zerowa_sprzedaz_vat`) też wystarcza, ale tylko przy braku jakiegokolwiek wpisu
    sprzedaży za `rok - 1`: gdy wpis się pojawi, liczy się ewidencja, a potwierdzenie przestaje działać."""
    obrot = obrot_sprzedazy_vat_roku(conn, rok - 1)
    if obrot != 0:
        return obrot
    start = podatki_profil.poczatek_dzialalnosci(conn, od_dzialalnosci)
    if start >= date(rok, 1, 1):
        return obrot
    if ewidencja_sprzedazy_roku(conn, rok - 1):
        return obrot
    if zerowa_sprzedaz_potwierdzona(conn, rok - 1):
        return obrot
    raise PodatkiError(
        f"Działalność zaczęła się przed {rok} r., a program nie ma ewidencji sprzedaży VAT za "
        f"{rok - 1} r. Zerowy obrót nie jest tu pewny, więc nie wiadomo, czy limit małego podatnika "
        f"jest dotrzymany. Wpisz sprzedaż za {rok - 1} r. w rejestrze sprzedaży VAT albo w raportach "
        f"kasy, albo potwierdź zerową sprzedaż za {rok - 1} r. poleceniem `maly-podatnik zerowa-sprzedaz "
        "potwierdz` albo na ekranie „VAT i JPK”, a potem ponów polecenie.",
        kod="podatki.maly_podatnik_brak_ewidencji",
    )


def ewidencja_sprzedazy_roku(conn: sqlite3.Connection, rok: int) -> bool:
    """Czy program ma jakikolwiek wpis sprzedaży VAT za `rok`: wiersz rejestru sprzedaży albo raportu kasy. Czysty odczyt."""
    wzor = f"{rok:04d}-%"
    return bool(
        conn.execute(
            "SELECT EXISTS(SELECT 1 FROM rejestr_vat_sprzedaz WHERE okres LIKE ?) "
            "OR EXISTS(SELECT 1 FROM rejestr_vat_raport_kasy WHERE okres LIKE ?)",
            (wzor, wzor),
        ).fetchone()[0]
    )


def zerowa_sprzedaz_potwierdzona(conn: sqlite3.Connection, rok: int) -> bool:
    """Czy podatnik potwierdził, że sprzedaż VAT za `rok` była zerowa (migracja 0427). Czysty odczyt."""
    return bool(
        conn.execute("SELECT EXISTS(SELECT 1 FROM zerowa_sprzedaz_vat WHERE rok = ?)", (rok,)).fetchone()[0]
    )


def obrot_sprzedazy_vat_roku(conn: sqlite3.Connection, rok: int) -> Decimal:
    """Wartość sprzedaży wraz z VAT za rok `rok` (art. 2 pkt 25 ustawy o VAT); patrz `obrot_sprzedazy_vat_okresow`."""
    return obrot_sprzedazy_vat_okresow(conn, od=f"{rok:04d}-01", do=f"{rok:04d}-12")


def obrot_sprzedazy_vat_okresow(conn: sqlite3.Connection, *, od: str, do: str) -> Decimal:
    """Wartość sprzedaży wraz z VAT z rejestru sprzedaży i raportów dobowych z kasy za okresy od `od` do `do`
    włącznie (RRRR-MM). Sprzedaż z kasy nie ma faktury, więc stoi tylko w `rejestr_vat_raport_kasy`,
    a do wartości sprzedaży wchodzi tak samo (art. 2 pkt 25 ustawy o VAT).

    Faktura do paragonu (typ FP) dokumentuje sprzedaż już ujętą w raporcie kasy, więc jej wiersza nie dolicza się
    drugi raz (art. 109 ust. 3d ustawy o VAT; tak samo `DaneOkresuJPK._sprzedaz_w_deklaracji`).

    Suma w Decimal: kolumny są tekstem, a SQL `SUM` nad tekstem liczyłby na floatach."""
    kolumny = ", ".join(_KOLUMNY_SPRZEDAZY_BRUTTO)
    wiersze = conn.execute(
        f"SELECT {kolumny} FROM rejestr_vat_sprzedaz WHERE okres BETWEEN ? AND ? AND typ_dokumentu IS NOT ?",
        (od, do, "FP"),
    ).fetchall()
    wiersze += conn.execute(
        "SELECT brutto FROM rejestr_vat_raport_kasy WHERE okres BETWEEN ? AND ?", (od, do)
    ).fetchall()
    suma = Decimal("0")
    for wiersz in wiersze:
        for kwota in wiersz:
            if kwota is not None:
                suma += Decimal(kwota)
    return suma
