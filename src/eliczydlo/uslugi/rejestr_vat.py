"""Rejestr VAT: eksport audytowy na żądanie.

`rejestr_vat.eksport.eksportuj_sprzedaz`/`eksportuj_zakup` istniały
dotąd wyłącznie jako skutek uboczny `uslugi.eksport.eksportuj_po_zmianie`
— bez żadnej drogi, którą właściciel mógłby je odtworzyć NA ŻĄDANIE,
tak jak `kpir eksportuj *` i `bank eksportuj` już pozwalają. Ten
moduł jest tą drogą, wzorem `uslugi.bank.eksportuj_wyciagi`: czysty
re-eksport, bez `kontekst`, bez wpisu w dzienniku zdarzeń, bo to
zdeterminowane odtworzenie pliku z już zaksięgowanego stanu rejestru —
nie nowe zdarzenie księgowe.

Rejestr VAT dzieli się na lata TAK SAMO jak wyciągi bankowe (kolumna
`okres` w formacie 'RRRR-MM', jeden plik na rok) — inaczej niż trzy
eksporty KPIR z (`srodki_trwale`/`remanenty`/`zamkniecia`), które
nie znają pojęcia roku i eksportują całą tabelę naraz. Stąd tu sygnatura
`list[Path]`, nie `Path | None` z.

Zapisy w tym module to dokument wewnętrzny (`zapisz_dokument_wewnetrzny`), nieodpłatne
przekazanie albo świadczenie, które rodzi VAT należny bez faktury, oraz raport dobowy z kasy
(`zapisz_raport_kasy`, RO). To zdarzenia księgowe, więc wpis idzie z kontekstem jak każdy zapis.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core import dziennik
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote, parsuj_kwote, parsuj_proporcje_ulamek
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import postepowania as podatki_postepowania
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki.momenty import okres_miesieczny
from eliczydlo.rejestr_vat import przemieszczenia as rv_przemieszczenia
from eliczydlo.kpir import model as kpir_model
from eliczydlo.rejestr_vat import raport_kasy, towar_art17, wewnetrzny
from eliczydlo.uslugi import bank as uslugi_bank
from eliczydlo.uslugi import ksiegi_dokumenty
from eliczydlo.uslugi.eksport import eksportuj_po_zmianie
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.uslugi.zamkniecie_okresu import czy_miesiac_zamkniety


def _lata_w_rejestrze(conn: sqlite3.Connection, tabela: str) -> list[int]:
    """Lata obecne w `tabela.okres` ('RRRR-MM') — eksport regenerujemy
    dla każdego z nich osobno, wzorem `uslugi.bank._lata_w_wyciagach`."""
    rows = conn.execute(f"SELECT DISTINCT substr(okres, 1, 4) FROM {tabela}").fetchall()
    return sorted(int(r[0]) for r in rows if r[0])


def _lata_sprzedazy(conn: sqlite3.Connection) -> list[int]:
    """Lata eksportu sprzedazy: faktury, raporty kasy (RO) i dokumenty WEW, tak jak w JPK."""
    return sorted(
        {
            rok
            for tabela in ("rejestr_vat_sprzedaz", "rejestr_vat_raport_kasy", "rejestr_vat_wewnetrzny")
            for rok in _lata_w_rejestrze(conn, tabela)
        }
    )


def eksportuj_sprzedaz(cfg: Konfiguracja, conn: sqlite3.Connection) -> list[Path]:
    """Regeneruje `dane/eksport/rejestr-vat-sprzedaz-{rok}.csv` dla każdego roku, w którym jest
    sprzedaż: faktura, raport kasy albo dokument WEW. Nic nie drukuje — wołający decyduje, jak
    pokazać listę plików."""
    from eliczydlo.rejestr_vat import eksport as rv_eksport

    eksport_dir = cfg.sciezka("eksport")
    return [
        rv_eksport.eksportuj_sprzedaz(conn, rok, eksport_dir / f"rejestr-vat-sprzedaz-{rok}.csv")
        for rok in _lata_sprzedazy(conn)
    ]


def eksportuj_zakup(cfg: Konfiguracja, conn: sqlite3.Connection) -> list[Path]:
    """Regeneruje `dane/eksport/rejestr-vat-zakup-{rok}.csv` dla
    każdego roku obecnego w `rejestr_vat_zakup`. Nic nie drukuje —
    wołający decyduje, jak pokazać listę plików."""
    from eliczydlo.rejestr_vat import eksport as rv_eksport

    eksport_dir = cfg.sciezka("eksport")
    return [
        rv_eksport.eksportuj_zakup(conn, rok, eksport_dir / f"rejestr-vat-zakup-{rok}.csv")
        for rok in _lata_w_rejestrze(conn, "rejestr_vat_zakup")
    ]


@dataclass(frozen=True)
class WynikDokumentuWewnetrznego:
    rejestr_id: int
    #: Numer dokumentu `WEW/RRRR/NNNN`.
    dowod: str
    okres: str
    #: Podatek należny (K_20, K_18 albo K_16). 0, gdy VAT nie powstaje.
    podatek: Decimal
    #: Pola K_xx wpisane do ewidencji; pusta mapa, gdy VAT nie powstaje.
    kwoty: dict[str, Decimal]
    #: Dlaczego VAT nie powstaje; `None`, gdy powstaje.
    powod_braku_vat: str | None

    @property
    def opis(self) -> str:
        """Jedno zdanie o wyniku dla wiersza poleceń, okna i strony (ten sam tekst wszędzie)."""
        if self.powod_braku_vat is not None:
            return (
                f"Zapisano {self.dowod} (okres {self.okres}): VAT należny nie powstaje. "
                f"{self.powod_braku_vat}"
            )
        return f"Zapisano {self.dowod} (okres {self.okres}): VAT należny {self.podatek} zł."


def _wybor(tekst: str | None, pole: str, dozwolone: tuple[str, ...]) -> str | None:
    """Pusty wybór to `None`, nie wartość domyślna (reguła 5). Inny napis niż dozwolony to odmowa."""
    if tekst is None or not tekst.strip():
        return None
    wybor = tekst.strip()
    if wybor not in dozwolone:
        raise NieprawidloweDaneError(
            f"Pole {pole!r}: wybierz jedno z {', '.join(dozwolone)}, dostałem {tekst!r}.",
            kod="rejestr_vat.dokument_wewnetrzny",
        )
    return wybor


_PRAWO_Z_WYBORU = {"tak": "pelne", "nie": "brak", "czesciowe": "czesciowe"}


def _prawo_do_odliczenia(wybor: str | None) -> str | None:
    return None if wybor is None else _PRAWO_Z_WYBORU[wybor]


def _ewidencja(tak_nie: str | None) -> bool | None:
    if tak_nie is None:
        return None
    return tak_nie == "tak"


@dataclass(frozen=True)
class WynikRaportuKasy:
    rejestr_id: int
    #: Numer raportu `RO/RRRR/NNNN`.
    dowod: str
    okres: str
    brutto: Decimal
    netto: Decimal
    podatek: Decimal
    #: Zdanie o zaksięgowaniu netto według toru podmiotu w dniu raportu (ksiąga, ewidencja ryczałtu albo KPiR).
    ksiegowanie: str
    #: Ostrzeżenie o progu zwolnienia z kas; `None`, gdy sprzedaż konsumentów mieści się w progu.
    uwaga: str | None

    @property
    def opis(self) -> str:
        """Jedno zdanie o wyniku dla wiersza polecenia, okna i strony (ten sam tekst wszędzie)."""
        tekst = (
            f"Zapisano {self.dowod} (okres {self.okres}): brutto {self.brutto} zł, "
            f"netto {self.netto} zł, VAT {self.podatek} zł. {self.ksiegowanie}"
        )
        return tekst if self.uwaga is None else f"{tekst} {self.uwaga}"


def _ksiegowanie_raportu(
    cfg: Konfiguracja, conn: sqlite3.Connection, dowod: str, raport: raport_kasy.RaportKasy
) -> str:
    """Zdanie o zaksięgowaniu raportu według toru podmiotu w dniu raportu. Raport zasila tylko rejestr VAT,
    a przychód księguje się osobno, bo program nie wie, czy ta sprzedaż nie jest już ujęta fakturą do paragonu.
    Spółka dekretuje brutto na konto należności, netto na przychód i VAT na VAT należny (dekret musi się bilansować).
    Ryczałt wpisuje ewidencję przychodów (profil jak przy fakturze, `faktury._wymagaj_nie_ryczalt`), a JDG na KPiR.
    Kont z planu kont program nie zgaduje: podaje je człowiek."""
    dzien, okres, netto = raport.data_raportu, raport.okres, raport.netto
    if ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return (
            "Przychód z raportu nie trafia do ksiąg sam: zaksięguj go dekretem "
            f"`ksiegi dekret ksieguj --data-operacji {dzien.isoformat()} --data-ksiegowania {dzien.isoformat()} "
            f"--opis \"Raport kasy {dowod}\" --typ-dowodu <typ z listy wg art. 20 ust. 2 UoR> "
            f"--pozycja <konto należności>:Wn:{formatuj_kwote(raport.brutto)} "
            f"--pozycja <konto przychodu>:Ma:{formatuj_kwote(netto)} "
            f"--pozycja <konto VAT należnego>:Ma:{formatuj_kwote(raport.podatek)}`, "
            "konta z planu kont podajesz sam, chyba że ta sprzedaż jest już zaksięgowana."
        )
    profil = podatki_profil.na_dzien_albo_brak(conn, dzien)
    if profil is not None and profil.forma_opodatkowania == "ryczalt":
        return (
            f"Przychód z raportu nie trafia do KPiR, bo podatnik na ryczałcie prowadzi ewidencję przychodów: "
            f"zapisz netto {netto} zł poleceniem `ryczalt przychod dodaj --data {dzien.isoformat()} "
            f"--kwota {netto} --dowod {dowod} --punkt <wg art. 12 ust. 1>`, chyba że ta sprzedaż jest już w ewidencji."
        )
    return (
        f"Przychód z raportu nie trafia do KPiR sam: zaksięguj netto {netto} zł poleceniem "
        f"`kpir zaksieguj przychod --rok {okres[:4]} --miesiac {okres} --data {dzien.isoformat()} "
        f"--opis \"Raport kasy {dowod}\" --kwota {netto} --dowod {dowod}`, "
        "chyba że ta sprzedaż jest już w KPiR."
    )


def zapisz_raport_kasy(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    data_raportu: str,
    brutto: str,
    stawka: str,
    potwierdz_druga_kase: bool = False,
) -> WynikRaportuKasy:
    """Zapisuje raport dobowy z kasy (RO) w `rejestr_vat_raport_kasy` i liczy netto oraz VAT.

    Jedna funkcja dla wiersza polecenia, okna i strony: wszystkie wejścia idą jako napisy
    z formularza. Pusta stawka i pusta kwota to odmowa, nie wartość domyślna (reguła 5).
    Gdy pozycja progu zwolnienia z kas (`raport_kasy.pozycje_limitu`) dotyczy roku raportu, wynik niesie jej zdanie
    (to samo co skrzynka), bo zwolnienia z obowiązku kas na ten rok może nie być. Gdy JPK za miesiąc raportu jest
    już złożony, wynik niesie zdanie o korekcie ewidencji (art. 109 ust. 3e ustawy o VAT).

    Raport z zamkniętego miesiąca to odmowa: zapis zmieniłby rozliczony rejestr VAT, a program nie
    ma wpisu korekty dla RO (`rejestr_vat.raport_kasy_zamkniety`).

    Ta sama data, stawka i kwota co wcześniejszy raport to odmowa, chyba że `potwierdz_druga_kase`
    mówi, że to druga kasa z tą samą kwotą (wtedy wpis przechodzi jako kolejny RO).

    Odmowy: `rejestr_vat.raport_kasy` (dane), `NieprawidloweDaneError` (data, kwota, zamknięty miesiąc)"""
    if not stawka.strip():
        raise NieprawidloweDaneError(
            "Podaj stawkę VAT raportu: 23, 8 albo 5.", kod="rejestr_vat.raport_kasy"
        )
    try:
        dzien = date.fromisoformat(data_raportu)
    except ValueError:
        raise NieprawidloweDaneError(
            f"Data {data_raportu!r} nie ma postaci RRRR-MM-DD.", kod="rejestr_vat.raport_kasy"
        ) from None
    kwota = parsuj_kwote(brutto)

    with operacja(conn, kontekst):
        with transakcja(conn):
            raport = raport_kasy.przygotuj(data_raportu=dzien, stawka=stawka.strip(), brutto=kwota)
            if czy_miesiac_zamkniety(cfg, conn, raport.okres):
                jpk_zamknietego = _jpk_zlozony_za_okres(conn, raport.okres)
                raise NieprawidloweDaneError(
                    f"Miesiąc {raport.okres} jest zamknięty, więc raport z {dzien.isoformat()} nie wchodzi do "
                    "zamkniętego rejestru VAT. Nic nie zapisano: zapis zmieniłby rozliczony rejestr.\n"
                    f"CO ZROBIĆ: {_zdanie_zamknietego_miesiaca(raport.okres, jpk_zamknietego)}",
                    kod="rejestr_vat.raport_kasy_zamkniety",
                )
            rejestr_id, dowod = raport_kasy.zapisz(
                conn, raport, potwierdzona_druga_kasa=potwierdz_druga_kase
            )
            # Te same pozycje co skrzynka, bez pozycji o braku daty rozpoczęcia: ta pojawia się przy każdym zapisie
            # bez daty w konfiguracji, więc zostaje w skrzynce.
            pozycje_kas = [
                p
                for p in raport_kasy.pozycje_limitu(cfg, conn, dzien.year)
                if not p.identyfikator.startswith("kasy-limit-bez-daty")
            ]
            jpk_zlozony = _jpk_zlozony_za_okres(conn, raport.okres)

    ksiegowanie = _ksiegowanie_raportu(cfg, conn, dowod, raport)
    uwagi: list[str] = [f"{p.tytul}: {p.zdanie}" for p in pozycje_kas]
    if jpk_zlozony:
        uwagi.append(_KOREKTA_JPK)
    return WynikRaportuKasy(
        rejestr_id=rejestr_id,
        dowod=dowod,
        okres=raport.okres,
        brutto=raport.brutto,
        netto=raport.netto,
        podatek=raport.podatek,
        ksiegowanie=ksiegowanie,
        uwaga=" ".join(uwagi) or None,
    )


#: Zdanie dla okresu, za który JPK jest już złożony: zmiana ewidencji wymaga korekty (art. 109 ust. 3e).
_KOREKTA_JPK = (
    "Za ten okres JPK jest już złożony, więc trzeba wysłać korektę ewidencji w ciągu 14 dni"
    " (art. 109 ust. 3e ustawy o VAT)."
)


def _zdanie_zamknietego_miesiaca(okres: str, jpk_zlozony: bool) -> str:
    """Co zrobić ze sprzedażą z raportu kasy za zamknięty miesiąc. Program nie wpisuje jej do zamkniętego rejestru,
    więc plik JPK z programu jej nie obejmie; korektę ewidencji wysyła się poza programem."""
    if jpk_zlozony:
        return (
            f"JPK za {okres} jest już przyjęty, więc korektę ewidencji trzeba wysłać w ciągu 14 dni "
            "(art. 109 ust. 3e ustawy o VAT). Plik korekty z programu nie obejmie tej sprzedaży, bo zamknięty miesiąc "
            "nie przyjmuje raportu: dopisz ją w korekcie poza programem."
        )
    return (
        f"JPK za {okres} nie jest złożony. Plik JPK z programu nie obejmie tej sprzedaży, bo zamknięty miesiąc "
        "nie przyjmuje raportu: dopisz ją do tego JPK poza programem, przed złożeniem."
    )


def _jpk_zlozony_za_okres(conn: sqlite3.Connection, miesiac: str) -> bool:
    """Czy urząd przyjął JPK_V7M za `miesiac` albo JPK_V7K za kwartał, w którym ten miesiąc leży.
    Złożenie kwartalne bywa zapisane na dowolnym miesiącu kwartału, więc sprawdza się cały zakres."""
    pierwszy, ostatni = podatki_postepowania.okres_kwartalu(miesiac)
    wiersz = conn.execute(
        "SELECT 1 FROM v_zlozenie WHERE status = 'przyjete' AND ("
        "((kanal = 'jpk_v7m' OR rodzaj = 'JPK_V7M') AND okres = ?) "
        "OR ((kanal = 'jpk_v7k' OR rodzaj = 'JPK_V7K') AND okres BETWEEN ? AND ?)) LIMIT 1",
        (miesiac, pierwszy, ostatni),
    ).fetchone()
    return wiersz is not None


def anuluj_dokument_wewnetrzny(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    dowod: str,
    powod: str,
) -> str:
    """Anuluje dokument wewnętrzny o numerze `dowod` (`WEW/RRRR/NNNN`, tak jak go program podał przy
    zapisie) w jednej transakcji z wpisem w dzienniku. Zwraca komunikat z numerem; gdy za miesiąc albo
    kwartał dokumentu JPK jest już złożony, dopisuje zdanie o korekcie ewidencji (art. 109 ust. 3e
    ustawy o VAT), bo to on wymaga korekty, a nie samo anulowanie. Korekta to nowy dokument, nie
    edycja starego: numer zostaje zajęty, a JPK i suma prezentów pomijają anulowany wiersz.

    Identyfikatorem jest numer, a nie id wiersza: id jest wewnętrzne i nie pokazuje się użytkownikowi,
    a numer jest unikalny w tabeli.

    Odmowy: `NieprawidloweDaneError` (brak numeru, brak powodu, już anulowany)."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            numer = wewnetrzny.anuluj(conn, dowod, powod)
            miesiac = conn.execute(
                "SELECT okres FROM rejestr_vat_wewnetrzny WHERE dowod_sprzedazy = ?", (numer,)
            ).fetchone()[0]
            jpk_zlozony = _jpk_zlozony_za_okres(conn, miesiac)
    komunikat = f"Anulowano {numer}. Poprawny dokument wystaw od nowa."
    if jpk_zlozony:
        komunikat += f" {_KOREKTA_JPK}"
    return komunikat


def usun_raport_kasy(cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, dowod: str) -> str:
    """Usuwa błędny raport kasy (RO) po numerze `RO/RRRR/NNNN`. Jedna funkcja dla CLI, okna i strony.

    Odmawia, gdy numeru nie ma albo gdy miesiąc raportu jest zamknięty: raport z zamkniętego
    miesiąca wszedł już do rozliczenia VAT, więc jego usunięcie zmieniłoby zamknięty rejestr.
    Wtedy błąd naprawia `storno_raportu_kasy`. Ślad zostaje w dzienniku zdarzeń. Gdy JPK za miesiąc
    raportu jest już złożony, komunikat niesie zdanie o korekcie ewidencji. Zwraca komunikat z numerem raportu."""
    numer = dowod.strip()
    if not numer:
        raise NieprawidloweDaneError(
            "Podaj numer raportu kasy do usunięcia, np. RO/2026/0003.", kod="rejestr_vat.raport_kasy"
        )
    with operacja(conn, kontekst):
        with transakcja(conn):
            okres = raport_kasy.okres_raportu(conn, numer)
            if czy_miesiac_zamkniety(cfg, conn, okres):
                raise NieprawidloweDaneError(
                    f"Raport {numer} należy do miesiąca {okres}, a ten jest zamknięty. Jego usunięcie "
                    "zmieniłoby rozliczony rejestr VAT, więc nic nie usunięto. Wpisz storno raportu "
                    "(`rejestr-vat raport-kasy-storno`) z dnia w otwartym miesiącu.",
                    kod="rejestr_vat.raport_kasy_zamkniety",
                )
            raport_kasy.usun(conn, numer)
            jpk_zlozony = _jpk_zlozony_za_okres(conn, okres)
    komunikat = f"Usunięto raport {numer}. Ślad zostaje w dzienniku zdarzeń."
    if jpk_zlozony:
        komunikat += f" {_KOREKTA_JPK}"
    return komunikat


def storno_raportu_kasy(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, dowod: str, data_storna: str
) -> str:
    """Storno raportu kasy (RO) po numerze `RO/RRRR/NNNN`: nowy wiersz z kwotami ze znakiem minus w miesiącu
    `data_storna` (`raport_kasy.storno`). Działa też dla raportu z zamkniętego miesiąca, którego
    usunąć nie wolno. Data storna musi być RRRR-MM-DD, nie wcześniejsza niż dzień raportu i nie może
    wypaść w zamkniętym miesiącu. Zwraca komunikat z numerem storna; gdy JPK za miesiąc raportu jest
    złożony, dopisuje zdanie o korekcie ewidencji, tak jak przy anulowaniu dokumentu WEW.

    Odmowy: `rejestr_vat.raport_kasy` (brak raportu, storno storna, drugie storno), `NieprawidloweDaneError`
    (brak numeru, data, zamknięty miesiąc storna)."""
    numer = dowod.strip()
    if not numer:
        raise NieprawidloweDaneError(
            "Podaj numer raportu kasy do storna, np. RO/2026/0003.", kod="rejestr_vat.raport_kasy"
        )
    try:
        dzien = date.fromisoformat(data_storna.strip())
    except ValueError:
        raise NieprawidloweDaneError(
            f"Data storna {data_storna!r} nie ma postaci RRRR-MM-DD.", kod="rejestr_vat.raport_kasy"
        ) from None
    okres_storna = okres_miesieczny(dzien)
    with operacja(conn, kontekst):
        with transakcja(conn):
            okres_raportu = raport_kasy.okres_raportu(conn, numer)
            if czy_miesiac_zamkniety(cfg, conn, okres_storna):
                raise NieprawidloweDaneError(
                    f"Miesiąc {okres_storna} jest zamknięty, więc storno nie może się w nim wpisać. "
                    "Wpisz storno z dnia w otwartym miesiącu. Nic nie stornowano.",
                    kod="rejestr_vat.raport_kasy_zamkniety",
                )
            _, numer_storna = raport_kasy.storno(conn, numer, dzien)
            jpk_zlozony = _jpk_zlozony_za_okres(conn, okres_raportu)
    komunikat = (
        f"Storno {numer_storna} raportu {numer} wpisane w okresie {okres_storna}. "
        f"Raport {numer} zostaje w rejestrze, a storno go równoważy."
    )
    if jpk_zlozony:
        komunikat += (
            f" Za okres {okres_raportu} JPK jest już złożony, więc trzeba wysłać korektę ewidencji w ciągu 14 dni"
            " (art. 109 ust. 3e ustawy o VAT)."
        )
    return komunikat


def zapisz_dokument_wewnetrzny(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rodzaj: str,
    data_zdarzenia: str,
    nazwa_odbiorcy: str,
    wartosc: str,
    stawka: str,
    ilosc: str | None = None,
    odliczenie: str | None = None,
    ewidencja: str | None = None,
) -> WynikDokumentuWewnetrznego:
    """Zapisuje dokument wewnętrzny w `rejestr_vat_wewnetrzny` i liczy jego K_xx.

    Jedna funkcja dla wiersza polecenia, okna i strony: wszystkie wejścia idą
    jako napisy z formularza (puste pole to brak wyboru, nie domyślna wartość).
    `wartosc` to cena nabycia towaru albo koszt świadczenia, bez VAT, w złotych za
    całą pozycję. `data_zdarzenia` to RRRR-MM-DD i wyznacza okres JPK.
    `odliczenie` to "tak", "nie" albo "czesciowe" (ta ostatnia wartość trafia do odmowy
    w `przygotuj`); `ewidencja` to "tak" albo "nie"; `ilosc` to liczba sztuk.
    Walidacja i zapis są w jednej transakcji: odmowa nie zostawia numeru.

    Odmowy: `rejestr_vat.dokument_wewnetrzny` (dane), `PodatkiError` (brak progu
    prezentu w rejestrze reguł), `NieprawidloweDaneError` (kwota, data)."""
    try:
        dzien = date.fromisoformat(data_zdarzenia)
    except ValueError:
        raise NieprawidloweDaneError(
            f"Data {data_zdarzenia!r} nie ma postaci RRRR-MM-DD.", kod="rejestr_vat.dokument_wewnetrzny"
        ) from None
    kwota = parsuj_kwote(wartosc)
    liczba_sztuk: int | None = None
    if ilosc is not None and ilosc.strip():
        try:
            liczba_sztuk = int(ilosc)
        except ValueError:
            raise NieprawidloweDaneError(
                f"Liczba sztuk {ilosc!r} nie jest liczbą całkowitą.", kod="rejestr_vat.dokument_wewnetrzny"
            ) from None
    wybor_odliczenia = _prawo_do_odliczenia(
        _wybor(odliczenie, "odliczenie", ("tak", "nie", "czesciowe"))
    )
    wybor_ewidencji = _ewidencja(_wybor(ewidencja, "ewidencja", ("tak", "nie")))

    with operacja(conn, kontekst):
        with transakcja(conn):
            dokument = wewnetrzny.przygotuj(
                conn,
                rodzaj=rodzaj,
                data_zdarzenia=dzien,
                nazwa_odbiorcy=nazwa_odbiorcy,
                wartosc=kwota,
                stawka=stawka,
                ilosc=liczba_sztuk,
                prawo_do_odliczenia=wybor_odliczenia,
                ewidencja=wybor_ewidencji,
            )
            rejestr_id, dowod = wewnetrzny.zapisz(conn, dokument)

    return WynikDokumentuWewnetrznego(
        rejestr_id=rejestr_id,
        dowod=dowod,
        okres=dokument.okres,
        podatek=dokument.podatek,
        kwoty=dokument.kwoty,
        powod_braku_vat=dokument.powod_braku_vat,
    )


@dataclass(frozen=True)
class WynikPrzemieszczenia:
    """Zapisane przemieszczenie: numer WEW, kwoty K_xx i zdanie o VAT dla CLI, okna i strony."""

    rejestr_id: int
    dowod: str
    okres: str
    rodzaj: str
    podstawa: str
    podatek: Decimal
    kwoty: dict[str, Decimal]
    powod_braku_vat: str | None

    @property
    def opis(self) -> str:
        if self.powod_braku_vat is not None:
            return f"Zapisano {self.dowod} (okres {self.okres}): {self.powod_braku_vat}"
        pola = ", ".join(f"{k.upper()} {v}" for k, v in self.kwoty.items())
        return f"Zapisano {self.dowod} (okres {self.okres}, {self.podstawa}): {pola}."


_PRAWO_WNT: dict[str, str] = {"tak": "pelne", "nie": "brak", "czesciowe": "czesciowe"}


def _data_przemieszczenia(tekst: str, pole: str) -> date:
    try:
        return date.fromisoformat(tekst)
    except (TypeError, ValueError):
        raise NieprawidloweDaneError(
            f"{pole}: {tekst!r} nie ma postaci RRRR-MM-DD.", kod="rejestr_vat.przemieszczenie"
        ) from None


def _wymagaj_czynnego_vat(cfg: Konfiguracja, conn: sqlite3.Connection, dzien: date, czynnosc: str) -> None:
    """WDT (także z ustania i rozliczenia call-off) i wysyłka call-off wymagają statusu czynnego VAT na dzień
    zdarzenia: WDT nie występuje, gdy sprzedaż jest zwolniona z art. 113 ust. 1 i 9 (art. 13 ust. 6 ustawy o VAT).
    Dla zwolnionego program nie liczy progu WNT z art. 11 ust. 2, więc odmawia zamiast zgadywać. Status z kartoteki
    na dzień zdarzenia (`podatki.profil`)."""
    status = podatki_profil.status_vat_biezacy(cfg, conn, dzien)
    if status != "czynny":
        raise NieprawidloweDaneError(
            f"{czynnosc} na {dzien.isoformat()} wymaga statusu czynnego VAT, a firma ma status {status}. "
            "Podatnik zwolniony z art. 113 nie dokonuje WDT, a program nie liczy progu WNT dla zwolnionego, "
            "więc tego zapisu nie przyjmuje. Zmień profil VAT na dzień zdarzenia, jeśli status się zmienił.",
            kod="rejestr_vat.przemieszczenie",
        )


def zapisz_przemieszczenie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rodzaj: str,
    data: str,
    kraj: str,
    wartosc: str,
    nr_vat_ue: str = "",
    stawka: str = "",
    odliczenie: str = "",
    proporcja: str = "",
    punkt: str = "",
    data_powrotu: str = "",
    opis: str = "",
    ilosc: str = "",
) -> WynikPrzemieszczenia:
    """Przemieszczenie własnego towaru (WDT z art. 13 ust. 3, WNT z art. 11 ust. 1, wyłączenie z
    art. 13 ust. 4). Ta sama funkcja dla CLI, okna i strony (reguła 4 `AGENTS.md`). Pola
    przychodzą jako napisy z formularza; pusty wybór to brak odpowiedzi, a brak wymaganego to odmowa.

    Odmowy: `rejestr_vat.przemieszczenie` (dane), `NieprawidloweDaneError` (kwota, data)."""
    dzien = _data_przemieszczenia(data, "Data przemieszczenia")
    powrot = None if not data_powrotu.strip() else _data_przemieszczenia(data_powrotu, "Data powrotu")
    kwota = parsuj_kwote(wartosc)
    stawka_wybor = None if not (stawka or "").strip() else stawka.strip()
    if stawka_wybor is not None and stawka_wybor not in rv_przemieszczenia.STAWKI:
        raise NieprawidloweDaneError(
            f"Stawka {stawka_wybor!r} nie jest dopuszczona. Dopuszczone: 23, 8, 5.",
            kod="rejestr_vat.przemieszczenie",
        )
    prawo = None
    if odliczenie is not None and odliczenie.strip():
        if odliczenie.strip() not in _PRAWO_WNT:
            raise NieprawidloweDaneError(
                f"Prawo do odliczenia {odliczenie!r}: wybierz tak, nie albo czesciowe.", kod="rejestr_vat.przemieszczenie"
            )
        prawo = _PRAWO_WNT[odliczenie.strip()]
    proporcja_wybor = None if not (proporcja or "").strip() else parsuj_proporcje_ulamek(proporcja)
    punkt_wybor = None if not (punkt or "").strip() else punkt.strip()
    with operacja(conn, kontekst):
        with transakcja(conn):
            dokument = rv_przemieszczenia.przygotuj(
                rodzaj=rodzaj,
                data=dzien,
                kraj=kraj,
                wartosc=kwota,
                nr_vat_ue=nr_vat_ue.strip() or None,
                stawka=stawka_wybor,
                prawo_do_odliczenia=prawo,
                proporcja=proporcja_wybor,
                punkt=punkt_wybor,
                data_powrotu=powrot,
                opis=opis.strip() or None,
                ilosc=ilosc.strip() or None,
            )
            if dokument.rodzaj in ("wdt", "wnt"):
                _wymagaj_czynnego_vat(cfg, conn, dzien, f"Przemieszczenie {dokument.rodzaj.upper()}")
            rejestr_id, dowod = rv_przemieszczenia.zapisz(conn, dokument)
    return WynikPrzemieszczenia(
        rejestr_id=rejestr_id,
        dowod=dowod,
        okres=dokument.okres,
        rodzaj=dokument.rodzaj,
        podstawa=dokument.podstawa,
        podatek=dokument.podatek,
        kwoty=dokument.kwoty,
        powod_braku_vat=dokument.powod_braku_vat,
    )


def zapisz_call_off(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nazwa_nabywcy: str,
    nr_vat_nabywcy: str,
    nr_vat_wlasny: str,
    data_wysylki: str,
    data_wprowadzenia: str,
    wartosc: str,
    adres_magazynu: str,
    opis: str,
    ilosc: str,
) -> int:
    """Wysyłka do magazynu call-off z Polski (art. 13h). Zwraca id wysyłki. Odmowy: `rejestr_vat.przemieszczenie`."""
    wysylka = rv_przemieszczenia.przygotuj_call_off(
        nazwa_nabywcy=nazwa_nabywcy,
        nr_vat_nabywcy=nr_vat_nabywcy,
        nr_vat_wlasny=nr_vat_wlasny,
        data_wysylki=_data_przemieszczenia(data_wysylki, "Data wysyłki"),
        data_wprowadzenia=_data_przemieszczenia(data_wprowadzenia, "Data wprowadzenia do magazynu"),
        wartosc=parsuj_kwote(wartosc),
        adres_magazynu=adres_magazynu,
        opis=opis,
        ilosc=ilosc,
    )
    with operacja(conn, kontekst):
        with transakcja(conn):
            _wymagaj_czynnego_vat(cfg, conn, wysylka.data_wysylki, "Wysyłka call-off")
            return rv_przemieszczenia.zapisz_call_off(conn, wysylka)


def przejecie_call_off(
    conn: sqlite3.Connection, *, kontekst: Kontekst, call_off_id: int, data: str, wartosc: str = ""
) -> int:
    """Nabywca przejął towar z magazynu call-off (art. 13i), całość albo część: pusta wartość to pozostała
    cała. Przejęcie zmniejsza pozostałą wartość wysyłki; gdy przejęto wszystko, wysyłka jest zamknięta."""
    dzien = _data_przemieszczenia(data, "Data przejęcia")
    kwota = _kwota_czesci(wartosc)
    with operacja(conn, kontekst):
        with transakcja(conn):
            return rv_przemieszczenia.przejecie(conn, call_off_id=call_off_id, data=dzien, wartosc=kwota)


def _kwota_czesci(wartosc: str) -> Decimal | None:
    """Pusta kwota to cała pozostała wartość wysyłki, tak jak przy przejęciu."""
    return None if not (wartosc or "").strip() else parsuj_kwote(wartosc)


def powrot_call_off(
    conn: sqlite3.Connection, *, kontekst: Kontekst, call_off_id: int, data: str, wartosc: str = ""
) -> int:
    """Towar z magazynu call-off (cały albo część) wrócił do Polski i jest w ewidencji (art. 13l ust. 2):
    zmniejsza pozostałą wartość bez WDT; reszta wysyłki zostaje otwarta."""
    dzien = _data_przemieszczenia(data, "Data powrotu")
    kwota = _kwota_czesci(wartosc)
    with operacja(conn, kontekst):
        with transakcja(conn):
            return rv_przemieszczenia.powrot(conn, call_off_id=call_off_id, data=dzien, wartosc=kwota)


def ustanie_call_off(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    call_off_id: int,
    data: str,
    powod: str,
    wartosc: str = "",
    nr_vat_wlasny: str = "",
) -> tuple[int, str]:
    """Warunki call-off przestały być spełnione przed terminem dla części towaru (art. 13k): WDT dnia
    zdarzenia za tę część. Brak numeru VAT UE podatnika w kraju magazynu przy wysyłce wymaga go tutaj.
    Zwraca (id przemieszczenia, numer WEW)."""
    dzien = _data_przemieszczenia(data, "Data zdarzenia")
    kwota = _kwota_czesci(wartosc)
    with operacja(conn, kontekst):
        with transakcja(conn):
            _wymagaj_czynnego_vat(cfg, conn, dzien, "WDT z art. 13 ust. 3 (ustanie warunków call-off)")
            return rv_przemieszczenia.ustanie_warunkow(
                conn,
                call_off_id=call_off_id,
                data=dzien,
                powod=powod,
                wartosc=kwota,
                nr_vat_wlasny=nr_vat_wlasny,
            )


def rozlicz_call_off(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    call_off_id: int,
    na_dzien: str,
    nr_vat_wlasny: str = "",
) -> tuple[int, str]:
    """Po terminie bez przejęcia zapisuje WDT z art. 13 ust. 3 dnia następnego po terminie
    (art. 13l). Brak numeru VAT UE podatnika w kraju magazynu przy wysyłce wymaga go tutaj.
    Zwraca (id przemieszczenia, numer WEW)."""
    dzien = _data_przemieszczenia(na_dzien, "Dzień rozliczenia")
    with operacja(conn, kontekst):
        with transakcja(conn):
            konwersja = rv_przemieszczenia.wiersz_call_off(conn, call_off_id).konwersja
            _wymagaj_czynnego_vat(cfg, conn, konwersja, "WDT z art. 13 ust. 3 (rozliczenie call-off)")
            return rv_przemieszczenia.rozlicz(
                conn, call_off_id=call_off_id, na_dzien=dzien, nr_vat_wlasny=nr_vat_wlasny
            )


def _komunikat_anulowania(tekst: str, jpk_zlozony: bool) -> str:
    if not jpk_zlozony:
        return tekst
    return tekst + (
        " Za ten okres JPK jest już złożony, więc trzeba wysłać korektę ewidencji w ciągu 14 dni"
        " (art. 109 ust. 3e ustawy o VAT)."
    )


def anuluj_przemieszczenie(conn: sqlite3.Connection, *, kontekst: Kontekst, dowod: str, powod: str) -> str:
    """Anuluje przemieszczenie WDT, WNT albo wyłączenie po numerze `WEW/RRRR/NNNN`. Wysyłka call-off, z której
    powstało WDT z art. 13 ust. 3, wraca do otwartych. Gdy za miesiąc JPK jest już złożony, komunikat mówi o korekcie.
    Ta sama funkcja co `rejestr-vat przemieszczenie-anuluj`. Zwraca numer anulowanego dokumentu."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            numer = rv_przemieszczenia.anuluj_przemieszczenie(conn, dowod=dowod, powod=powod)
            okres = conn.execute(
                "SELECT okres FROM rejestr_vat_przemieszczenie WHERE dowod_sprzedazy = ?", (numer,)
            ).fetchone()[0]
            jpk_zlozony = _jpk_zlozony_za_okres(conn, okres)
    return _komunikat_anulowania(f"Anulowano przemieszczenie {numer}.", jpk_zlozony)


def _rozepnij_zaplaty(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, faktura_zakupu_id: int, numer: str, dzien: date
) -> tuple[tuple[tuple[int, str, str], ...], tuple[date, ...]]:
    """Rozpina zapłaty wycofywanej dostawy. Program nie ma innej drogi do rozpięcia przypisania faktury zakupu z pozycją
    wyciągu: `bank propozycje cofnij` odpina tylko wpłaty podatkowe, a przypisanie z `bank dopasuj` zostaje. Pozycje
    wracają do nierozliczonych, a różnica kursowa każdej zapłaty stornuje się wpisem KPiR w miesiącu późniejszej z dat:
    wycofania albo zapłaty, bo różnica powstaje przy zapłacie (art. 24c). Gdy ten miesiąc jest zamknięty, odmawia cała
    operacja, zanim cokolwiek zapisze. Wołający ma otwartą transakcję, więc wszystko cofa się razem.

    Zwraca (pozycje wyciągu jako (id, data waluty, kwota), daty stornowanych różnic kursowych)."""
    pozycje = tuple(
        (r[0], r[1], r[2])
        for r in conn.execute(
            "SELECT id, data_waluty, kwota FROM wyciag_pozycja WHERE faktura_zakupu_id = ? ORDER BY id",
            (faktura_zakupu_id,),
        ).fetchall()
    )
    roznice = conn.execute(
        "SELECT id, pozycja_id, kpir_wpis_id, data_platnosci FROM roznica_kursowa WHERE faktura_zakupu_id = ? "
        "ORDER BY id",
        (faktura_zakupu_id,),
    ).fetchall()
    # Daty storn liczymy i sprawdzamy przed pierwszym zapisem, żeby zamknięty miesiąc odmówił całej operacji,
    # a nie zostawił część storn w KPiR.
    dni_storn = {
        roznica_id: max(dzien, date.fromisoformat(data_platnosci))
        for roznica_id, _, wpis_id, data_platnosci in roznice
        if wpis_id is not None
    }
    for dzien_storna in dni_storn.values():
        miesiac = dzien_storna.strftime("%Y-%m")
        if czy_miesiac_zamkniety(cfg, conn, miesiac):
            raise NieprawidloweDaneError(
                f"Różnica kursowa z zapłaty stornuje się w miesiącu {miesiac}, a ten miesiąc w KPiR jest "
                "zamknięty. Nic nie wycofano.",
                kod="kpir.miesiac_zamkniety",
            )
    daty_storn: list[date] = []
    for roznica_id, pozycja_id, wpis_id, _ in roznice:
        if wpis_id is not None:
            dzien_storna = dni_storn[roznica_id]
            kol10, kol15 = conn.execute(
                "SELECT kol10_pozostale_przychody, kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?", (wpis_id,)
            ).fetchone()
            zero = Decimal("0")
            # Koszt storna dzieli pulę kosztów miesiąca ze storno zakupu, więc nie schodzi poniżej zera.
            kpir_model.zaksieguj_storno_roznicy_kursowej(
                conn,
                rok=dzien_storna.year,
                miesiac=dzien_storna.strftime("%Y-%m"),
                data_zdarzenia=dzien_storna,
                numer_dowodu=numer,
                opis=f"Storno różnicy kursowej wpisu {wpis_id}: dostawa wycofana",
                kol10=zero - Decimal(kol10),
                koszt=Decimal(kol15),
            )
            daty_storn.append(dzien_storna)
        # Wiersz różnicy ma unikatowe `pozycja_id`, więc zostaje usunięty, a nie zostawiony przy nierozliczonej pozycji.
        conn.execute("DELETE FROM roznica_kursowa WHERE id = ?", (roznica_id,))
        dziennik.zapisz(
            conn,
            operacja="roznica_kursowa_usunieta_przy_wycofaniu",
            encja="roznica_kursowa",
            encja_id=roznica_id,
            dane_przed={"pozycja_id": pozycja_id, "kpir_wpis_id": wpis_id, "faktura_zakupu_id": faktura_zakupu_id},
        )
    for pozycja_id in pozycje:
        conn.execute(
            "UPDATE wyciag_pozycja SET faktura_zakupu_id = NULL, pewnosc_dopasowania = NULL, zaplata_mpp = NULL "
            "WHERE id = ?",
            (pozycja_id,),
        )
        dziennik.zapisz(
            conn,
            operacja="wyciag_pozycja_rozpieta_przy_wycofaniu",
            encja="wyciag_pozycja",
            encja_id=pozycja_id,
            dane_przed={"faktura_zakupu_id": faktura_zakupu_id},
            dane_po={"faktura_zakupu_id": None},
        )
    return pozycje, tuple(daty_storn)


def _opis_rozpietych_zaplat(
    pozycje: tuple[tuple[int, str, str], ...], gotowka: tuple[tuple[int, str, str], ...]
) -> str:
    """Zdania o zapłatach dostawy, które po wycofaniu trzeba zapisać od nowa, z datą i kwotą. Pozycje wyciągu wracają
    do nierozliczonych i przypisuje się je do nowej faktury w banku. Zapłaty gotówkowe bez rachunku
    (`zaplata_bez_rachunku`) zostają przy wycofanej fakturze, więc zapisuje się je przy nowej. Kwota z wyciągu jest
    ujemna dla wydatku, stąd `abs`; kwota gotówkowa jest dodatnia."""
    zdania: list[str] = []
    if pozycje:
        wpisy = "; ".join(
            f"{data}, {formatuj_kwote(abs(Decimal(kwota)))} zł (pozycja wyciągu id {pozycja_id})"
            for pozycja_id, data, kwota in pozycje
        )
        zdania.append(
            f"Pozycje wyciągu wracają do nierozliczonych: {wpisy}. Przypisz je do nowej faktury: "
            "`bank rozstrzygnij --pozycja ID --faktura-zakup ID`."
        )
    if gotowka:
        wpisy = "; ".join(
            f"{data}, {formatuj_kwote(Decimal(kwota))} zł (zapłata bez rachunku id {zaplata_id})"
            for zaplata_id, data, kwota in gotowka
        )
        zdania.append(
            f"Zapłaty gotówkowe bez rachunku zostają przy wycofanej fakturze: {wpisy}. "
            "Zapisz je przy nowej fakturze: "
            "`kontrahenci zaplata-bez-rachunku --faktura ID --kwota KWOTA --data RRRR-MM-DD`."
        )
    return "".join(f" {zdanie}" for zdanie in zdania)


def wycofaj_dostawe_art17(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_zakupu_id: int,
    data_storna: str,
    powod: str,
) -> str:
    """Wycofuje dostawę towaru z art. 17 ust. 1 pkt 5 po zapisie, po id faktury zakupu. Dwa skutki w jednej
    transakcji: oba wiersze rejestru VAT i faktura dostają znacznik anulowania (z powodem i datą), a KPiR
    dostaje storno kosztu w miesiącu `data_storna`. Przypisane pozycje wyciągu wracają do nierozliczonych
    (`_rozepnij_zaplaty`), a różnice kursowe z nich stornują się w KPiR w miesiącu późniejszej z dat: wycofania
    albo zapłaty. Po zapisie
    eksport zakupu za rok dostawy i za rok storna jest zapisany od nowa. Ta sama funkcja co
    `rejestr-vat dostawa-art17-anuluj`, okno i strona.

    Odmowy, bez zapisu: pusty powód, zła data, faktura, która nie jest dostawą z art. 17, dostawa już wycofana,
    data przed wystawieniem faktury, zamknięty miesiąc storna albo storna różnicy kursowej, faktura w ewidencji
    środków trwałych.
    Złożony JPK za okres dostawy nie blokuje wycofania: tak jak przy anulowaniu przemieszczenia komunikat mówi,
    że trzeba wysłać korektę ewidencji (art. 109 ust. 3e ustawy o VAT)."""
    powod_tekst = (powod or "").strip()
    if not powod_tekst:
        raise NieprawidloweDaneError(
            "Podaj powód wycofania dostawy: wpis trafi do rejestru VAT i do dziennika zdarzeń.",
            kod="rejestr_vat.dostawa_art17_anulowanie",
        )
    try:
        dzien = date.fromisoformat(data_storna.strip())
    except ValueError:
        raise NieprawidloweDaneError(
            f"Data wycofania {data_storna!r} nie ma postaci RRRR-MM-DD.",
            kod="rejestr_vat.dostawa_art17_anulowanie",
        ) from None
    okres_storna = okres_miesieczny(dzien)
    with operacja(conn, kontekst):
        with transakcja(conn):
            wiersz = conn.execute(
                "SELECT numer_faktury, data_wystawienia, data_obowiazku, art17_dostawa, anulowano_data "
                "FROM faktura_zakupu WHERE id = ?",
                (faktura_zakupu_id,),
            ).fetchone()
            if wiersz is None or wiersz[3] != 1:
                raise NieprawidloweDaneError(
                    f"Faktura zakupu id={faktura_zakupu_id} nie jest dostawą z art. 17 ust. 1 pkt 5. Nic nie wycofano.",
                    kod="rejestr_vat.dostawa_art17_anulowanie",
                )
            numer, wystawiona, obowiazek, _, anulowano = wiersz
            if anulowano is not None:
                raise NieprawidloweDaneError(
                    f"Dostawa z faktury {numer} jest już wycofana (od {anulowano}). Nic nie wycofano.",
                    kod="rejestr_vat.dostawa_art17_anulowanie",
                )
            if dzien < date.fromisoformat(wystawiona):
                raise NieprawidloweDaneError(
                    f"Data wycofania {dzien.isoformat()} jest przed wystawieniem faktury {numer} ({wystawiona}). "
                    "Nic nie wycofano.",
                    kod="rejestr_vat.dostawa_art17_anulowanie",
                )
            if czy_miesiac_zamkniety(cfg, conn, okres_storna):
                raise NieprawidloweDaneError(
                    f"Miesiąc {okres_storna} w KPiR jest zamknięty, więc storno kosztu nie może się w nim wpisać. "
                    "Program nie otwiera zamkniętego miesiąca. Omyłkę koryguje się w miesiącu zakupu, "
                    "nie wycofaniem z inną datą. Nic nie wycofano.",
                    kod="kpir.miesiac_zamkniety",
                )
            if conn.execute(
                "SELECT 1 FROM srodek_trwaly WHERE faktura_zakupu_id = ? LIMIT 1", (faktura_zakupu_id,)
            ).fetchone():
                raise NieprawidloweDaneError(
                    f"Faktura {numer} jest w ewidencji środków trwałych, a program nie stornuje odpisów "
                    "amortyzacyjnych. Nic nie wycofano.",
                    kod="rejestr_vat.dostawa_art17_anulowanie",
                )
            pozycje, daty_storn = _rozepnij_zaplaty(
                cfg, conn, faktura_zakupu_id=faktura_zakupu_id, numer=numer, dzien=dzien
            )
            gotowka = tuple(
                (r[0], r[1], r[2])
                for r in conn.execute(
                    "SELECT id, data, kwota FROM zaplata_bez_rachunku WHERE faktura_zakupu_id = ? ORDER BY id",
                    (faktura_zakupu_id,),
                ).fetchall()
            )
            kpir_model.zaksieguj_storno_zakupu(conn, faktura_zakupu_id=faktura_zakupu_id, data_zdarzenia=dzien)
            towar_art17.anuluj_dostawe(conn, faktura_zakupu_id=faktura_zakupu_id, powod=powod_tekst, data=dzien)
            okres_vat = obowiazek[:7]
            jpk_zlozony = _jpk_zlozony_za_okres(conn, okres_vat)
        # Wycofany wiersz znika z eksportu zakupu (`anulowany_powod IS NULL`), więc plik za rok dostawy i za rok
        # storna trzeba zapisać od nowa, zanim wołający dostanie komunikat.
        for rok in sorted({int(obowiazek[:4]), dzien.year, *(d.year for d in daty_storn)}):
            eksportuj_po_zmianie(cfg, conn, rok)
        # Rozpięta pozycja wyciągu ma wyzerowane `faktura_zakupu_id` i `pewnosc_dopasowania`, a obie kolumny są w
        # `wyciagi-{rok}.csv`. Każda mutacja `wyciag_pozycja` kończy się regeneracją tego pliku.
        if pozycje:
            uslugi_bank.eksportuj_wyciagi(cfg, conn)
    zaplaty = _opis_rozpietych_zaplat(pozycje, gotowka)
    if daty_storn:
        zaplaty += f" Różnica kursowa z zapłaty stornowana w KPiR: {len(daty_storn)} wpis(y)."
    return _komunikat_anulowania(
        f"Wycofano dostawę z faktury {numer}: wiersze rejestru VAT za {okres_vat} oznaczone, "
        f"storno kosztu w KPiR w {okres_storna}.{zaplaty}",
        jpk_zlozony,
    )


def zapisz_dowod_przemieszczenia(
    conn: sqlite3.Connection, *, kontekst: Kontekst, dowod: str, data_otrzymania: date, dokument: str
) -> str:
    """Wpisuje dowód wywozu do WDT z przemieszczenia po numerze `WEW/RRRR/NNNN` (art. 42 ust. 14 ustawy o VAT).
    Bez dowodu JPK za okres WDT powstaje bez tej dostawy, a stawka krajowa idzie tylko do JPK. Ta sama funkcja co
    `rejestr-vat przemieszczenie-dowod`,
    okno i strona. Zwraca numer WEW."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            numer = rv_przemieszczenia.zapisz_dowod_wywozu(
                conn, dowod=dowod, data_otrzymania=data_otrzymania, dokument=dokument
            )
    return numer


def zapisz_stawke_krajowa_przemieszczenia(
    conn: sqlite3.Connection, *, kontekst: Kontekst, dowod: str, stawka: str
) -> str:
    """Wpisuje stawkę krajową WDT z przemieszczenia (art. 42 ust. 12 ustawy o VAT). Bez niej dostawa bez dowodu
    w terminie nie wejdzie do JPK za okres, w którym ma wejść ze stawką krajową (art. 42 ust. 12). Ta sama funkcja co
    `rejestr-vat przemieszczenie-stawka`, okno i strona. Zwraca numer WEW."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            numer = rv_przemieszczenia.zapisz_stawke_krajowa(conn, dowod=dowod, stawka=stawka)
    return numer


def anuluj_call_off(conn: sqlite3.Connection, *, kontekst: Kontekst, call_off_id: int, powod: str) -> str:
    """Anuluje wysyłkę call-off bez żywych przejęć, powrotów i WDT. Korekta dotyczy miesiąca wysyłki (VAT-UE, grupa 4).
    Ta sama funkcja co `rejestr-vat call-off anuluj`."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            rv_przemieszczenia.anuluj_call_off(conn, call_off_id=call_off_id, powod=powod)
            miesiac = conn.execute(
                "SELECT substr(data_wysylki, 1, 7) FROM rejestr_vat_call_off WHERE id = ?", (call_off_id,)
            ).fetchone()[0]
            jpk_zlozony = _jpk_zlozony_za_okres(conn, miesiac)
    return _komunikat_anulowania(f"Anulowano wysyłkę call-off {call_off_id}.", jpk_zlozony)


def anuluj_zdarzenie_call_off(conn: sqlite3.Connection, *, kontekst: Kontekst, zdarzenie_id: int, powod: str) -> str:
    """Anuluje przejęcie albo powrót z wysyłki call-off. Korekta dotyczy tylko powrotu: jego pozycja VAT-UE
    (grupa 4, flaga 2) przypada na miesiąc powrotu. Ta sama funkcja co `rejestr-vat call-off anuluj-zdarzenie`."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            rv_przemieszczenia.anuluj_zdarzenie_call_off(conn, zdarzenie_id=zdarzenie_id, powod=powod)
            rodzaj, data = conn.execute(
                "SELECT rodzaj, data FROM rejestr_vat_call_off_zdarzenie WHERE id = ?", (zdarzenie_id,)
            ).fetchone()
            jpk_zlozony = rodzaj == "powrot" and _jpk_zlozony_za_okres(conn, data[:7])
    return _komunikat_anulowania(f"Anulowano zdarzenie {zdarzenie_id} ({rodzaj}) wysyłki call-off.", jpk_zlozony)


def zamknij_wylaczenie(conn: sqlite3.Connection, *, kontekst: Kontekst, dowod: str, na_dzien: str) -> str:
    """Zapisuje powrót towaru z wyłączenia z art. 13 ust. 4 (pkt 6-8), gdy data powrotu nie była znana przy wpisie.
    Ta sama funkcja co `rejestr-vat wylaczenie powrot`, okno i strona."""
    dzien = _data_przemieszczenia(na_dzien, "Data powrotu")
    with operacja(conn, kontekst):
        with transakcja(conn):
            rv_przemieszczenia.zamknij_wylaczenie_powrotem(conn, dowod=dowod, data_powrotu=dzien)
    return f"Zapisano powrót towaru z wyłączenia {dowod.strip()} z dnia {dzien.isoformat()}."


def ustanie_wylaczenia(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, dowod: str, na_dzien: str, nr_vat_ue: str
) -> str:
    """Ustanie warunków wyłączenia z art. 13 ust. 4 (art. 13 ust. 5): WDT z obowiązkiem w dniu ustania. Status VAT
    na ten dzień jak przy każdym WDT. Ta sama funkcja co `rejestr-vat wylaczenie ustanie`, okno i strona."""
    dzien = _data_przemieszczenia(na_dzien, "Dzień ustania")
    with operacja(conn, kontekst):
        with transakcja(conn):
            _wymagaj_czynnego_vat(cfg, conn, dzien, "WDT z ustania wyłączenia")
            _, numer = rv_przemieszczenia.ustanie_wylaczenia(conn, dowod=dowod, data=dzien, nr_vat_ue=nr_vat_ue)
    return f"Ustanie wyłączenia {dowod.strip()}: WDT {numer} z dnia {dzien.isoformat()}, okres {dzien.strftime('%Y-%m')}."


def otwarte_wylaczenia(conn: sqlite3.Connection) -> str:
    """Lista wyłączeń bez powrotu i bez ustania, jeden wiersz na wyłączenie. Ta sama funkcja co
    `rejestr-vat wylaczenie otwarte`, okno i strona."""
    wiersze = rv_przemieszczenia.otwarte_wylaczenia(conn)
    if not wiersze:
        return "Brak otwartych wyłączeń z art. 13 ust. 4."
    linie = []
    for w in wiersze:
        termin = "" if w.termin_pkt_8 is None else f", termin pkt 8: {w.termin_pkt_8.isoformat()}"
        linie.append(
            f"{w.numer}  wyjazd {w.data.isoformat()}  {w.kraj}  {w.wartosc} PLN  pkt {w.punkt}{termin}  "
            f"opis: {w.opis or 'brak'}  ilość: {w.ilosc or 'brak'}"
        )
    return "\n".join(linie)
