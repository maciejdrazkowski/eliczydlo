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
from eliczydlo.core import zegar
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote, parsuj_kwote, parsuj_proporcje_ulamek
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki.momenty import okres_miesieczny
from eliczydlo.rejestr_vat import przemieszczenia as rv_przemieszczenia
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale
from eliczydlo.faktury.model import STAWKI_RAPORTU_KASY
from eliczydlo.rejestr_vat import raport_kasy, towar_art17, wewnetrzny
from eliczydlo.rejestr_vat.model import jpk_zlozony_za_okres
from eliczydlo.uslugi import bank as uslugi_bank
from eliczydlo.uslugi import ksiegi_dokumenty
from eliczydlo.uslugi import vat_ue as uslugi_vat_ue
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.uslugi.zamkniecie_okresu import czy_miesiac_zamkniety


def _lata_w_rejestrze(conn: sqlite3.Connection, tabela: str) -> list[int]:
    """Lata obecne w `tabela.okres` ('RRRR-MM') — eksport regenerujemy
    dla każdego z nich osobno, wzorem `uslugi.bank._lata_w_wyciagach`."""
    rows = conn.execute(f"SELECT DISTINCT substr(okres, 1, 4) FROM {tabela}").fetchall()
    return sorted(int(r[0]) for r in rows if r[0])


def _lata_przemieszczen(conn: sqlite3.Connection, warunek: str) -> set[int]:
    """Lata nieanulowanych przemieszczeń spełniających `warunek` (SQL po `rejestr_vat_przemieszczenie`)."""
    rows = conn.execute(
        f"SELECT DISTINCT substr(okres, 1, 4) FROM rejestr_vat_przemieszczenie WHERE {warunek} AND anulowany_powod IS NULL"
    ).fetchall()
    return {int(r[0]) for r in rows if r[0]}


def _lata_sprzedazy(conn: sqlite3.Connection) -> list[int]:
    """Lata eksportu sprzedazy: faktury, raporty kasy (RO), dokumenty WEW, WNT z przemieszczeń i WDT z przemieszczeń
    w okresie, w którym JPK je wykazuje (po stawce krajowej to okres późniejszy niż obowiązek)."""
    lata = {
        rok
        for tabela in ("rejestr_vat_sprzedaz", "rejestr_vat_raport_kasy", "rejestr_vat_wewnetrzny")
        for rok in _lata_w_rejestrze(conn, tabela)
    }
    lata |= _lata_w_rejestrze_bez_wycofanych(conn, "rejestr_vat_import_uslug", "anulowany_powod IS NULL")
    lata |= _lata_w_rejestrze_bez_wycofanych(conn, "rejestr_vat_dostawa_art17", "anulowany_powod IS NULL")
    lata |= _lata_w_rejestrze_bez_wycofanych(conn, "rejestr_vat_nabycie_towarow", "wycofane_dnia IS NULL")
    from eliczydlo.rejestr_vat import eksport as rv_eksport

    return sorted(lata | _lata_przemieszczen(conn, "rodzaj = 'wnt'") | rv_eksport.lata_wdt_przemieszczen(conn))


def _lata_w_rejestrze_bez_wycofanych(conn: sqlite3.Connection, tabela: str, warunek: str) -> set[int]:
    """Lata `tabela.okres` bez wycofanych wierszy: wycofany wiersz nie wchodzi do eksportu, więc nie tworzy pliku."""
    rows = conn.execute(f"SELECT DISTINCT substr(okres, 1, 4) FROM {tabela} WHERE {warunek}").fetchall()
    return {int(r[0]) for r in rows if r[0]}


def _lata_zakupu(conn: sqlite3.Connection) -> list[int]:
    """Lata eksportu zakupu: faktury zakupu i WNT z przemieszczeń z prawem do odliczenia, tak jak w JPK."""
    lata = set(_lata_w_rejestrze(conn, "rejestr_vat_zakup"))
    lata |= _lata_w_rejestrze_bez_wycofanych(
        conn, "rejestr_vat_nabycie_towarow", "wycofane_dnia IS NULL AND vat_do_odliczenia_pln IS NOT NULL"
    )
    return sorted(lata | _lata_przemieszczen(conn, "rodzaj = 'wnt' AND prawo_do_odliczenia IN ('pelne', 'czesciowe')"))


def eksportuj_sprzedaz(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int | None = None) -> list[Path]:
    """Regeneruje `dane/eksport/rejestr-vat-sprzedaz-{rok}.csv` dla każdego roku, w którym jest
    sprzedaż: faktura, raport kasy, dokument WEW albo WDT/WNT z przemieszczenia. Gdy podano `rok`, pisze tylko ten rok,
    jeśli jest na liście lat. Nic nie drukuje — wołający decyduje, jak pokazać listę plików."""
    from eliczydlo.rejestr_vat import eksport as rv_eksport

    eksport_dir = cfg.sciezka("eksport")
    return [
        rv_eksport.eksportuj_sprzedaz(conn, lata_rok, eksport_dir / f"rejestr-vat-sprzedaz-{lata_rok}.csv")
        for lata_rok in _lata_sprzedazy(conn)
        if rok is None or lata_rok == rok
    ]


def eksportuj_zakup(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int | None = None) -> list[Path]:
    """Regeneruje `dane/eksport/rejestr-vat-zakup-{rok}.csv` dla każdego roku, w którym jest zakup
    albo WNT z przemieszczenia z prawem do odliczenia. Gdy podano `rok`, pisze tylko ten rok, jeśli jest na liście lat.
    Nic nie drukuje — wołający decyduje, jak pokazać listę plików."""
    from eliczydlo.rejestr_vat import eksport as rv_eksport

    eksport_dir = cfg.sciezka("eksport")
    return [
        rv_eksport.eksportuj_zakup(conn, lata_rok, eksport_dir / f"rejestr-vat-zakup-{lata_rok}.csv")
        for lata_rok in _lata_zakupu(conn)
        if rok is None or lata_rok == rok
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
    #: Zdanie o korekcie za okres ze złożonym plikiem; `None`, gdy nie ma czego korygować.
    uwaga: str | None

    @property
    def opis(self) -> str:
        """Jedno zdanie o wyniku dla wiersza poleceń, okna i strony (ten sam tekst wszędzie)."""
        if self.powod_braku_vat is not None:
            tekst = (
                f"Zapisano {self.dowod} (okres {self.okres}): VAT należny nie powstaje. "
                f"{self.powod_braku_vat}"
            )
        else:
            tekst = f"Zapisano {self.dowod} (okres {self.okres}): VAT należny {self.podatek} zł."
        return _dopisz_uwage(tekst, self.uwaga)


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
        # Zwolniona i 0 % nie mają VAT należnego: pozycja z kwotą zero w dekrecie to zapis, którego nie ma.
        pozycja_vat = f" --pozycja <konto VAT należnego>:Ma:{formatuj_kwote(raport.podatek)}" if raport.podatek else ""
        return (
            "Przychód z raportu nie trafia do ksiąg sam: zaksięguj go dekretem "
            f"`ksiegi dekret ksieguj --data-operacji {dzien.isoformat()} --data-ksiegowania {dzien.isoformat()} "
            f"--opis \"Raport kasy {dowod}\" --typ-dowodu <typ z listy wg art. 20 ust. 2 UoR> "
            f"--pozycja <konto należności>:Wn:{formatuj_kwote(raport.brutto)} "
            f"--pozycja <konto przychodu>:Ma:{formatuj_kwote(netto)}{pozycja_vat}`, "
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

    Raport z zamkniętego miesiąca to odmowa (`rejestr_vat.raport_kasy_zamkniety`), bo zapis zmieniłby rozliczony
    rejestr VAT. Wyjątek: z tego dnia jest stornowany raport. Wtedy nowy raport zastępuje błędny, a bez niego JPK
    miesiąca straciłby tę sprzedaż.

    Ta sama data, stawka i kwota co wcześniejszy raport to odmowa, chyba że `potwierdz_druga_kase`
    mówi, że to druga kasa z tą samą kwotą (wtedy wpis przechodzi jako kolejny RO).

    Odmowy: `rejestr_vat.raport_kasy` (dane), `NieprawidloweDaneError` (data, kwota, zamknięty miesiąc)"""
    if not stawka.strip():
        raise NieprawidloweDaneError(
            f"Podaj stawkę VAT raportu: {', '.join(STAWKI_RAPORTU_KASY)}.", kod="rejestr_vat.raport_kasy"
        )
    try:
        dzien = date.fromisoformat(data_raportu)
    except ValueError:
        raise NieprawidloweDaneError(
            f"Data {data_raportu!r} nie ma postaci RRRR-MM-DD.", kod="rejestr_vat.raport_kasy"
        ) from None
    _wymagaj_nie_z_przyszlosci(dzien, "rejestr_vat.raport_kasy")
    kwota = parsuj_kwote(brutto)

    with operacja(conn, kontekst):
        with transakcja(conn):
            raport = raport_kasy.przygotuj(data_raportu=dzien, stawka=stawka.strip(), brutto=kwota)
            _wymagaj_czynnego_vat_raportu(cfg, conn, dzien, raport.stawka)
            if czy_miesiac_zamkniety(cfg, conn, raport.okres) and not raport_kasy.ma_stornowany_raport(conn, dzien):
                jpk_zamknietego = jpk_zlozony_za_okres(conn, raport.okres)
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
            jpk_zlozony = jpk_zlozony_za_okres(conn, raport.okres)

    ksiegowanie = _ksiegowanie_raportu(cfg, conn, dowod, raport)
    uwagi: list[str] = [f"{p.tytul}: {p.zdanie}" for p in pozycje_kas]
    if jpk_zlozony:
        uwagi.append(KOREKTA_JPK)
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
KOREKTA_JPK = (
    "Za ten okres JPK jest już złożony, więc trzeba wysłać korektę ewidencji w ciągu 14 dni"
    " (art. 109 ust. 3e ustawy o VAT)."
)
#: Zdanie dla okresu, którego JPK ma wysyłkę bez znanego wyniku: nie wiadomo, czy urząd go przyjął, więc korekta
#: ewidencji jest warunkowa i zdanie o złożeniu by nie było prawdziwe.
KOREKTA_JPK_WYSYLKA = (
    "Wysyłka JPK obejmująca ten okres nie ma wyniku. Jeśli urząd ją przyjął, trzeba wysłać korektę ewidencji"
    " w ciągu 14 dni (art. 109 ust. 3e ustawy o VAT)."
)


def _zdanie_zamknietego_miesiaca(okres: str, jpk_zlozony: bool) -> str:
    """Co zrobić z raportem kasy za zamknięty miesiąc. Do zamkniętego rejestru wchodzi tylko raport zastępujący
    stornowany; innej sprzedaży program nie wpisuje, więc plik JPK z programu jej nie obejmie i korektę ewidencji
    wysyła się poza programem."""
    if jpk_zlozony:
        poza_programem = (
            f"JPK za {okres} jest już przyjęty, więc korektę ewidencji trzeba wysłać w ciągu 14 dni "
            "(art. 109 ust. 3e ustawy o VAT). Plik korekty z programu nie obejmie tej sprzedaży, bo zamknięty miesiąc "
            "nie przyjmuje raportu: dopisz ją w korekcie poza programem."
        )
    else:
        poza_programem = (
            f"JPK za {okres} nie jest złożony. Plik JPK z programu nie obejmie tej sprzedaży, bo zamknięty miesiąc "
            "nie przyjmuje raportu: dopisz ją do tego JPK poza programem, przed złożeniem."
        )
    return (
        f"{poza_programem} Jeśli ten raport zastępuje błędny raport z tego samego dnia, najpierw stornuj błędny "
        "(`rejestr-vat raport-kasy-storno`). Jedno storno przyjmuje jeden raport zastępujący z tego dnia; każdy "
        "kolejny raport z tego dnia, także na inną stawkę, dopisz w korekcie JPK poza programem."
    )


def anuluj_dokument_wewnetrzny(
    cfg: Konfiguracja,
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
            _wymagaj_otwartego_miesiaca(cfg, conn, miesiac, "Anulowanie dokumentu WEW", jpk=True, vat_ue=False)
            uwaga = _uwaga_korekt(conn, miesiac, jpk=True, vat_ue=False)
    return _dopisz_uwage(f"Anulowano {numer}. Poprawny dokument wystaw od nowa.", uwaga)


def _wymagaj_nie_z_przyszlosci(dzien: date, kod: str) -> None:
    """Dokument z datą po dzisiejszym dniu opisuje zdarzenie, które jeszcze nie nastąpiło, więc program go nie wpisuje.
    Dzień bierze się z zegara programu, a nie z maszyny, żeby testy mogły go zamrozić."""
    dzis = zegar.teraz().date()
    if dzien > dzis:
        raise NieprawidloweDaneError(
            f"Data {dzien.isoformat()} jest z przyszłości (dziś {dzis.isoformat()}). Program wpisuje tylko zdarzenia, "
            "które już się stały. Nic nie zapisano.",
            kod=kod,
        )


def _zdanie_wpisow_raportu(cfg: Konfiguracja, conn: sqlite3.Connection, numer: str) -> str:
    """Wpisy w księdze z przychodem raportu `numer` (KPiR, ryczałt, dekret spółki) i polecenie, które je wycofuje.
    Program nie księguje ani nie stornuje sam: podaje wpis i polecenie. Przychód z KPiR liczy się sumą wpisów o tym
    dowodzie osobno dla każdego miesiąca, więc storno ręczne i storno programu razem dają zero i nic nie zostaje do
    wycofania. Ryczałt podaje resztę wpisu po korektach, a dekret, który ma już storno, pomija."""
    zdania: list[str] = []
    for (miesiac,) in conn.execute(
        "SELECT miesiac FROM kpir_wpis WHERE kol4_nr_dowodu = ? GROUP BY miesiac ORDER BY miesiac",
        (numer,),
    ).fetchall():
        wiersze = conn.execute(
            "SELECT lp, data_zdarzenia, kol11_razem_przychod FROM kpir_wpis WHERE kol4_nr_dowodu = ? AND miesiac = ? "
            "ORDER BY id",
            (numer, miesiac),
        ).fetchall()
        suma = sum((Decimal(kol11) for _, _, kol11 in wiersze), Decimal("0"))
        lp = ", ".join(str(wiersz[0]) for wiersz in wiersze)
        if suma == 0:
            zdania.append(
                f"W KPiR przychód z tego raportu za {miesiac} jest już wycofany (Lp {lp}), więc nic nie trzeba wycofywać."
            )
        elif suma < 0:
            zdania.append(
                f"W KPiR wpisy Lp {lp} za {miesiac} dają ujemną sumę przychodu z tego raportu: wyjaśnij to poza programem."
            )
        elif czy_miesiac_zamkniety(cfg, conn, miesiac):
            zdania.append(
                f"W KPiR wpisy Lp {lp} za {miesiac} mają przychód z tego raportu, a miesiąc jest zamknięty: "
                "korektę wpisu KPiR robi się poza programem."
            )
        else:
            zdania.append(
                f"W KPiR wpisy Lp {lp} za {miesiac} mają przychód z tego raportu: storno `kpir zaksieguj przychod "
                f'--rok {miesiac[:4]} --miesiac {miesiac} --data {wiersze[0][1]} --opis "Storno raportu kasy {numer}" '
                f"--kwota=-{suma:.2f} --dowod {numer}`."
            )
    for ryczalt_id, kwota in conn.execute(
        "SELECT id, kwota FROM ryczalt_przychod WHERE numer_dowodu = ? AND korygowany_id IS NULL ORDER BY id",
        (numer,),
    ).fetchall():
        korekty = conn.execute("SELECT kwota FROM ryczalt_przychod WHERE korygowany_id = ?", (ryczalt_id,)).fetchall()
        reszta = Decimal(kwota) + sum((Decimal(korekta[0]) for korekta in korekty), Decimal("0"))
        if reszta > 0:
            zdania.append(
                f"W ewidencji ryczałtu wpis {ryczalt_id} ma przychód z tego raportu: korekta `ryczalt przychod skoryguj "
                f"--id {ryczalt_id} --kwota {reszta:.2f} --data RRRR-MM-DD --dowod {numer}`."
            )
    for (dekret_id,) in conn.execute(
        "SELECT id FROM dekret WHERE (numer_dowodu = ? OR opis = ?) AND status = 'zatwierdzony' "
        "AND storno_do_dekretu_id IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM dekret AS s WHERE s.storno_do_dekretu_id = dekret.id) ORDER BY id",
        (numer, f"Raport kasy {numer}"),
    ).fetchall():
        zdania.append(
            f"W księgach dekret {dekret_id} ma przychód z tego raportu: storno `ksiegi dekret storno --dekret "
            f'{dekret_id} --data-ksiegowania RRRR-MM-DD --opis "Storno raportu kasy {numer}"`.'
        )
    return " ".join(zdania)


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
                    "(`rejestr-vat raport-kasy-storno`), które wpisze się w miesiącu raportu.",
                    kod="rejestr_vat.raport_kasy_zamkniety",
                )
            raport_kasy.usun(conn, numer)
            jpk_zlozony = jpk_zlozony_za_okres(conn, okres)
            zdanie_wpisow = _zdanie_wpisow_raportu(cfg, conn, numer)
    komunikat = f"Usunięto raport {numer}. Ślad zostaje w dzienniku zdarzeń."
    if zdanie_wpisow:
        komunikat += f" {zdanie_wpisow}"
    if jpk_zlozony:
        komunikat += f" {KOREKTA_JPK}"
    return komunikat


def storno_raportu_kasy(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, dowod: str, data_storna: str
) -> str:
    """Storno raportu kasy (RO) po numerze `RO/RRRR/NNNN`: nowy wiersz z kwotami ze znakiem minus w miesiącu
    raportu (`raport_kasy.storno`), także gdy ten miesiąc jest zamknięty. To korekta ewidencji za okres
    błędu (art. 109 ust. 3e ustawy o VAT), więc zamknięcie miesiąca jej nie blokuje. Data storna musi być
    RRRR-MM-DD i nie wcześniejsza niż dzień raportu; trafia do dziennika. Zwraca komunikat z numerem storna; gdy
    miesiąc raportu jest zamknięty, komunikat mówi, że poprawny raport za ten dzień można wpisać, a gdy JPK za ten
    miesiąc jest złożony, dopisuje zdanie o korekcie ewidencji, tak jak przy anulowaniu dokumentu WEW.

    Odmowy: `rejestr_vat.raport_kasy` (brak raportu, storno storna, drugie storno), `NieprawidloweDaneError`
    (brak numeru, data)."""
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
    with operacja(conn, kontekst):
        with transakcja(conn):
            okres_raportu = raport_kasy.okres_raportu(conn, numer)
            _, numer_storna = raport_kasy.storno(conn, numer, dzien)
            zamkniety = czy_miesiac_zamkniety(cfg, conn, okres_raportu)
            jpk_zlozony = jpk_zlozony_za_okres(conn, okres_raportu)
            zdanie_wpisow = _zdanie_wpisow_raportu(cfg, conn, numer)
    komunikat = (
        f"Storno {numer_storna} raportu {numer} wpisane w okresie {okres_raportu}. "
        f"Raport {numer} zostaje w rejestrze, a storno go równoważy."
    )
    if zdanie_wpisow:
        komunikat += f" {zdanie_wpisow}"
    if zamkniety:
        komunikat += (
            f" Miesiąc {okres_raportu} jest zamknięty, ale po tym stornie program przyjmie poprawny raport z tego samego "
            "dnia (`rejestr-vat raport-kasy`, w oknie i na stronie „Raport kasy (RO)”)."
        )
    if jpk_zlozony:
        komunikat += f" {KOREKTA_JPK}"
    return komunikat


def zapisz_dokument_wewnetrzny(
    cfg: Konfiguracja,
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
    `odliczenie` to "tak", "nie" albo "czesciowe" (częściowe daje VAT od całej ceny, jak pełne, art. 7 ust. 2);
    `ewidencja` to "tak" albo "nie"; `ilosc` to liczba sztuk.
    Walidacja i zapis są w jednej transakcji: odmowa nie zostawia numeru.

    Odmowy: `rejestr_vat.dokument_wewnetrzny` (dane), `PodatkiError` (brak progu
    prezentu w rejestrze reguł), `NieprawidloweDaneError` (kwota, data)."""
    try:
        dzien = date.fromisoformat(data_zdarzenia)
    except ValueError:
        raise NieprawidloweDaneError(
            f"Data {data_zdarzenia!r} nie ma postaci RRRR-MM-DD.", kod="rejestr_vat.dokument_wewnetrzny"
        ) from None
    _wymagaj_nie_z_przyszlosci(dzien, "rejestr_vat.dokument_wewnetrzny")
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
            rok = f"{dzien.year:04d}"
            zamkniete = frozenset(
                okres
                for okres in (f"{rok}-{miesiac:02d}" for miesiac in range(1, 13))
                if czy_miesiac_zamkniety(cfg, conn, okres)
            )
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
                zamkniete_okresy=zamkniete,
            )
            _wymagaj_otwartego_miesiaca(cfg, conn, dokument.okres, "Zapis dokumentu WEW", jpk=True, vat_ue=False)
            rejestr_id, dowod = wewnetrzny.zapisz(conn, dokument)
            uwagi = (dokument.uwaga_zamknietych, _uwaga_korekt(conn, dokument.okres, jpk=True, vat_ue=False))
            uwaga = " ".join(u for u in uwagi if u) or None

    return WynikDokumentuWewnetrznego(
        rejestr_id=rejestr_id,
        dowod=dowod,
        okres=dokument.okres,
        podatek=dokument.podatek,
        kwoty=dokument.kwoty,
        powod_braku_vat=dokument.powod_braku_vat,
        uwaga=uwaga,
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
    #: Zdanie o korekcie za okres ze złożonym plikiem; `None`, gdy nie ma czego korygować.
    uwaga: str | None

    @property
    def opis(self) -> str:
        if self.powod_braku_vat is not None:
            tekst = f"Zapisano {self.dowod} (okres {self.okres}): {self.powod_braku_vat}"
        else:
            pola = ", ".join(f"{k.upper()} {v}" for k, v in self.kwoty.items())
            tekst = f"Zapisano {self.dowod} (okres {self.okres}, {self.podstawa}): {pola}."
        return _dopisz_uwage(tekst, self.uwaga)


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
            "więc tego zapisu nie przyjmuje. Jeśli status się zmienił, popraw go na dzień zdarzenia (firma w profilu, spółka w kartotece statusu VAT).",
            kod="rejestr_vat.przemieszczenie",
        )


def _wymagaj_czynnego_vat_raportu(cfg: Konfiguracja, conn: sqlite3.Connection, dzien: date, stawka: str) -> None:
    """Stawka zw w raporcie kasy to sprzedaż zwolniona z art. 113, a licznik limitu tego zwolnienia nie czyta raportów
    kasy. Dlatego RO zw przyjmuje tylko podatnik ze statusem czynnym VAT na dzień raportu. Brak ustalonego statusu
    to odmowa, nie domysł. Odmowa wskazuje drogę, która zlicza sprzedaż zwolnioną: fakturę zwolniony_113 ze stawką zw."""
    if stawka != "zw":
        return
    status = podatki_profil.status_vat_biezacy(cfg, conn, dzien)
    if status != "czynny":
        raise NieprawidloweDaneError(
            f"Raport kasy na stawkę zw wymaga statusu czynnego VAT na dzień {dzien.isoformat()}, a firma ma status "
            f"{status}. Licznik limitu zwolnienia z art. 113 nie liczy raportów kasy, więc zwolniony nie wpisuje tu "
            "sprzedaży zwolnionej. Taką sprzedaż udokumentuj fakturą w trybie zwolniony_113 ze stawką zw.",
            kod="rejestr_vat.raport_kasy",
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
            wdt_lub_wnt = dokument.rodzaj in ("wdt", "wnt")
            if wdt_lub_wnt:
                _wymagaj_czynnego_vat(cfg, conn, dzien, f"Przemieszczenie {dokument.rodzaj.upper()}")
            _wymagaj_otwartego_miesiaca(
                cfg,
                conn,
                dokument.okres,
                f"Zapis przemieszczenia {dokument.rodzaj.upper()}",
                jpk=dokument.rodzaj != "wylaczenie",
                vat_ue=wdt_lub_wnt,
            )
            rejestr_id, dowod = rv_przemieszczenia.zapisz(conn, dokument)
            uwaga = _uwaga_korekt(
                conn, dokument.okres, jpk=dokument.rodzaj != "wylaczenie", vat_ue=wdt_lub_wnt
            )
    return WynikPrzemieszczenia(
        rejestr_id=rejestr_id,
        dowod=dowod,
        okres=dokument.okres,
        rodzaj=dokument.rodzaj,
        podstawa=dokument.podstawa,
        podatek=dokument.podatek,
        kwoty=dokument.kwoty,
        powod_braku_vat=dokument.powod_braku_vat,
        uwaga=uwaga,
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
) -> tuple[int, str | None]:
    """Wysyłka do magazynu call-off z Polski (art. 13h). Zwraca (id wysyłki, zdanie o korekcie VAT-UE grupy 4 albo None).
    Odmowy: `rejestr_vat.przemieszczenie`."""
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
            id_wysylki = rv_przemieszczenia.zapisz_call_off(conn, wysylka)
            uwaga = _uwaga_call_off(conn, okres_miesieczny(wysylka.data_wysylki))
    return id_wysylki, uwaga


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
) -> tuple[int, str | None]:
    """Towar z magazynu call-off (cały albo część) wrócił do Polski i jest w ewidencji (art. 13l ust. 2):
    zmniejsza pozostałą wartość bez WDT; reszta wysyłki zostaje otwarta. Zwraca (id zdarzenia, zdanie o
    korekcie VAT-UE grupy 4 za miesiąc powrotu albo None)."""
    dzien = _data_przemieszczenia(data, "Data powrotu")
    kwota = _kwota_czesci(wartosc)
    with operacja(conn, kontekst):
        with transakcja(conn):
            zdarzenie_id = rv_przemieszczenia.powrot(conn, call_off_id=call_off_id, data=dzien, wartosc=kwota)
            uwaga = _uwaga_call_off(conn, okres_miesieczny(dzien))
    return zdarzenie_id, uwaga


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
) -> tuple[int, str, str | None]:
    """Warunki call-off przestały być spełnione przed terminem dla części towaru (art. 13k): WDT dnia
    zdarzenia za tę część. Brak numeru VAT UE podatnika w kraju magazynu przy wysyłce wymaga go tutaj.
    Zwraca (id przemieszczenia, numer WEW, zdanie o korekcie JPK i VAT-UE za okres WDT albo None). Zamknięty miesiąc
    nie odmawia: WDT wpisuje się w swój okres, a korektę trzeba złożyć tylko wtedy, gdy plik jest już złożony."""
    dzien = _data_przemieszczenia(data, "Data zdarzenia")
    kwota = _kwota_czesci(wartosc)
    with operacja(conn, kontekst):
        with transakcja(conn):
            _wymagaj_czynnego_vat(cfg, conn, dzien, "WDT z art. 13 ust. 3 (ustanie warunków call-off)")
            id_przem, numer = rv_przemieszczenia.ustanie_warunkow(
                conn,
                call_off_id=call_off_id,
                data=dzien,
                powod=powod,
                wartosc=kwota,
                nr_vat_wlasny=nr_vat_wlasny,
            )
            uwaga = _uwaga_korekt_przemieszczenia(conn, id_przem)
            return id_przem, numer, uwaga


def rozlicz_call_off(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    call_off_id: int,
    na_dzien: str,
    nr_vat_wlasny: str = "",
) -> tuple[int, str, str | None]:
    """Po terminie bez przejęcia zapisuje WDT z art. 13 ust. 3 dnia następnego po terminie
    (art. 13l). Brak numeru VAT UE podatnika w kraju magazynu przy wysyłce wymaga go tutaj.
    Zwraca (id przemieszczenia, numer WEW, zdanie o korekcie JPK i VAT-UE za okres WDT albo None). Zamknięty miesiąc
    nie odmawia: WDT wpisuje się w swój okres, a korektę trzeba złożyć tylko wtedy, gdy plik jest już złożony."""
    dzien = _data_przemieszczenia(na_dzien, "Dzień rozliczenia")
    with operacja(conn, kontekst):
        with transakcja(conn):
            konwersja = rv_przemieszczenia.wiersz_call_off(conn, call_off_id).konwersja
            _wymagaj_czynnego_vat(cfg, conn, konwersja, "WDT z art. 13 ust. 3 (rozliczenie call-off)")
            id_przem, numer = rv_przemieszczenia.rozlicz(
                conn, call_off_id=call_off_id, na_dzien=dzien, nr_vat_wlasny=nr_vat_wlasny
            )
            uwaga = _uwaga_korekt_przemieszczenia(conn, id_przem)
            return id_przem, numer, uwaga


_KOREKTA_VAT_UE = (
    "Za ten okres VAT-UE jest już złożony, więc korektę informacji podsumowującej trzeba wysłać niezwłocznie"
    " (art. 101 ustawy o VAT). Program jej nie wysyła: złóż korektę VAT-UE poza programem."
)


def _uwaga_korekt(conn: sqlite3.Connection, okres: str, *, jpk: bool, vat_ue: bool) -> str | None:
    """Zdania o korektach za `okres`, każde tylko wtedy, gdy dany plik jest złożony. `jpk` i `vat_ue` mówią,
    czy zmieniony wpis wchodzi do tego pliku: JPK (ewidencja, art. 109 ust. 3e) albo VAT-UE (informacja, art. 101)."""
    zdania: list[str] = []
    if jpk and jpk_zlozony_za_okres(conn, okres):
        zdania.append(KOREKTA_JPK)
    if vat_ue and uslugi_vat_ue.zlozona(conn, okres):
        zdania.append(_KOREKTA_VAT_UE)
    return " ".join(zdania) or None


def _dopisz_uwage(tekst: str, uwaga: str | None) -> str:
    return tekst if uwaga is None else f"{tekst} {uwaga}"


def _uwaga_call_off(conn: sqlite3.Connection, okres: str) -> str | None:
    """Odnotowanie korekty grupy 4 VAT-UE za `okres`. Program jej nie wysyła, a składa się ją poza nim i odnotowuje w
    programie. Zdanie idzie tylko przy złożonej informacji, której pozycje call-off różnią się od rejestru
    (`vat_ue.lista_call_off`), i podaje polecenie z kodem tej listy."""
    if not uslugi_vat_ue.zlozona(conn, okres):
        return None
    lista = uslugi_vat_ue.lista_call_off(conn, okres)
    if not lista.pozycje:
        return None
    return (
        f"Pozycje call-off za {okres} różnią się od złożonej informacji VAT-UE: korektę grupy 4 składa się poza "
        f"programem, a potem odnotowuje `vat-ue odnotuj-call-off --okres {okres} --potwierdzam {lista.kod}`."
    )


def _uwaga_korekt_przemieszczenia(conn: sqlite3.Connection, przemieszczenie_id: int) -> str | None:
    """Korekta JPK i VAT-UE za okres WDT (`rejestr_vat_przemieszczenie.okres`), nie za dzień zdarzenia."""
    okres = conn.execute(
        "SELECT okres FROM rejestr_vat_przemieszczenie WHERE id = ?", (przemieszczenie_id,)
    ).fetchone()[0]
    return _uwaga_korekt(conn, okres, jpk=True, vat_ue=True)


def _wymagaj_otwartego_miesiaca(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    sprawa: str,
    *,
    jpk: bool,
    vat_ue: bool,
    wycofanie: bool = False,
    vat_9m: bool = False,
) -> None:
    """Zapis albo anulowanie wpisu WEW lub przemieszczenia w zamkniętym miesiącu zmieniłoby rozliczony rejestr VAT,
    więc program odmawia tak jak przy raporcie kasy i podaje drogę wyjścia. `sprawa` to opis po polsku. Odmowa
    rzuca wyjątek w transakcji wywołała, więc wcześniejszy zapis tego samego wywołania się cofa."""
    if not czy_miesiac_zamkniety(cfg, conn, okres):
        return
    droga: list[str] = []
    # Wycofanie usuwa wpis z JPK, więc poza programem wpis z JPK się usuwa, a nie dopisuje.
    poprawka_jpk = "usuń ją z tego JPK poza programem" if wycofanie else "dopisz ją do tego JPK poza programem"
    poprawka_korekty = "usuń ją w korekcie poza programem" if wycofanie else "wpisz ją w korekcie poza programem"
    if jpk:
        if jpk_zlozony_za_okres(conn, okres):
            droga.append(
                f"JPK za {okres} jest już przyjęty, więc korektę ewidencji trzeba wysłać w ciągu 14 dni "
                "(art. 109 ust. 3e ustawy o VAT). Plik korekty z programu nie obejmie tej sprawy, bo zamknięty miesiąc "
                f"nie przyjmuje zapisu: {poprawka_korekty}."
            )
        else:
            droga.append(
                f"JPK za {okres} nie jest złożony. Plik JPK z programu nie obejmie tej sprawy, bo zamknięty miesiąc "
                f"nie przyjmuje zapisu: {poprawka_jpk}, przed złożeniem."
            )
    if vat_ue and uslugi_vat_ue.zlozona(conn, okres):
        droga.append(
            "Za ten okres VAT-UE jest złożony: korektę informacji podsumowującej wyślij niezwłocznie poza programem "
            "(art. 101 ustawy o VAT)."
        )
    if not (jpk or vat_ue or vat_9m):
        droga.append(
            "Import usługi zwolnionej u usługodawcy nie ma ani wiersza rejestru, ani podatku do wykazania, więc tę sprawę "
            "wyjaśnia się poza programem: program nie otwiera zamkniętego miesiąca."
        )
    if vat_9m:
        droga.append(
            f"Podatek z importu wykazuje się w VAT-9M za {okres}: jeśli ta deklaracja jest złożona, jej korektę "
            "składa się poza programem (art. 99 ust. 9 ustawy o VAT)."
        )
    if vat_9m:
        skutek = "zmiana zmieniłaby rozliczoną deklarację VAT-9M"
    elif jpk or vat_ue:
        skutek = "zmiana zmieniłaby rozliczony rejestr VAT"
    else:
        skutek = "zmiana zmieniłaby rozliczony miesiąc"
    raise NieprawidloweDaneError(
        f"{sprawa} wpisuje się w miesiąc {okres}, a ten jest zamknięty. Nic nie zmieniono: {skutek}.\nCO ZROBIĆ: "
        + (" ".join(droga) if droga else "wpisz tę sprawę w korekcie ewidencji poza programem."),
        kod="rejestr_vat.zamkniety_miesiac",
    )


def _wymagaj_otwartego_wdt(cfg: Konfiguracja, conn: sqlite3.Connection, przemieszczenie_id: int, sprawa: str) -> None:
    """WDT z ustania albo rozliczenia powstaje w miesiącu swojego obowiązku, więc odmowa idzie według tego miesiąca."""
    okres = conn.execute(
        "SELECT okres FROM rejestr_vat_przemieszczenie WHERE id = ?", (przemieszczenie_id,)
    ).fetchone()[0]
    _wymagaj_otwartego_miesiaca(cfg, conn, okres, sprawa, jpk=True, vat_ue=True)


def anuluj_przemieszczenie(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, dowod: str, powod: str
) -> str:
    """Anuluje przemieszczenie WDT, WNT albo wyłączenie po numerze `WEW/RRRR/NNNN`. Wysyłka call-off, z której
    powstało WDT z art. 13 ust. 3, wraca do otwartych, także gdy jego miesiąc jest zamknięty. Gdy za miesiąc złożono JPK albo VAT-UE, komunikat mówi o korekcie tego pliku; wyłączenie nie wchodzi do żadnego z nich.
    Ta sama funkcja co `rejestr-vat przemieszczenie-anuluj`. Zwraca zdanie o anulowaniu z numerem
    `WEW/RRRR/NNNN` (CLI, okno i strona pokazują je wprost)."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            numer = rv_przemieszczenia.anuluj_przemieszczenie(conn, dowod=dowod, powod=powod)
            okres, rodzaj, call_off_id = conn.execute(
                "SELECT okres, rodzaj, call_off_id FROM rejestr_vat_przemieszczenie WHERE dowod_sprzedazy = ?", (numer,)
            ).fetchone()
            wdt_lub_wnt = rodzaj in ("wdt", "wnt")
            # WDT z magazynu call-off anuluje się także w zamkniętym miesiącu: wysyłka wraca do otwartych, a komunikat
            # niesie korektę. Pozostałe przemieszczenia w zamkniętym miesiącu odmawiają jak dotąd.
            if not (rodzaj == "wdt" and call_off_id is not None):
                _wymagaj_otwartego_miesiaca(
                    cfg, conn, okres, "Anulowanie przemieszczenia", jpk=rodzaj != "wylaczenie", vat_ue=wdt_lub_wnt
                )
            uwaga = _uwaga_korekt(conn, okres, jpk=rodzaj != "wylaczenie", vat_ue=wdt_lub_wnt)
    return _dopisz_uwage(f"Anulowano przemieszczenie {numer}.", uwaga)


def zapisz_dowod_przemieszczenia(
    conn: sqlite3.Connection, *, kontekst: Kontekst, numer: str, data_otrzymania: str, dokument: str
) -> str:
    """Dowód wywozu WDT z przemieszczenia (art. 42 ust. 14 ustawy o VAT): dzień otrzymania i opis. Ta sama funkcja co
    `rejestr-vat przemieszczenie-dowod`, okno i strona. Odmowa nic nie zapisuje."""
    dzien = _data_przemieszczenia(data_otrzymania, "Data otrzymania dowodu")
    with operacja(conn, kontekst):
        with transakcja(conn):
            rv_przemieszczenia.zapisz_dowod(conn, numer=numer, data_otrzymania=dzien, dokument=dokument)
    return (
        f"Zapisano dowód wywozu przemieszczenia {numer.strip()} z dnia {dzien.isoformat()}. Przed terminem "
        "deklaracji daje 0 %; po terminie program wykazuje go korektą (art. 42 ust. 12a ustawy o VAT)."
    )


def zapisz_stawke_przemieszczenia(
    conn: sqlite3.Connection, *, kontekst: Kontekst, numer: str, stawka_vat: str
) -> str:
    """Stawka krajowa dla WDT z przemieszczenia, gdy dowodu brak (art. 42 ust. 12 ustawy o VAT). Ta sama funkcja co
    `rejestr-vat przemieszczenie-stawka`, okno i strona."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            rv_przemieszczenia.zapisz_stawke(conn, numer=numer, stawka_vat=stawka_vat)
    return f"Zapisano stawkę krajową {stawka_vat} % dla przemieszczenia {numer.strip()}."


#: Rodzaj zakupu spoza KSeF, który wycofuje polecenie. CLI, okno i strona podają swój rodzaj, a usługa odmawia,
#: gdy faktura jest innego rodzaju, zanim cokolwiek zapisze.
RODZAJ_DOSTAWA_ART17 = "dostawa-art17"
RODZAJ_IMPORT_USLUG = "import-uslug"

#: Zdanie o korekcie podatku wykazanego w VAT-9M: importu podatnika nieczynnego nie ma w rejestrze ani w JPK.
_ZDANIE_VAT_9M = (
    "Podatek z tego importu wykazuje się w VAT-9M za {okres} (art. 99 ust. 9 ustawy o VAT). Program nie zapisuje "
    "wiersza rejestru VAT dla tego importu, więc jeśli deklaracja jest już złożona, jej korektę składa się poza programem."
)


def _rozepnij_zaplaty(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    faktura_zakupu_id: int,
    numer: str,
    dzien: date,
    opis_wycofania: str,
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
        "SELECT r.id, r.pozycja_id, r.kpir_wpis_id, w.data_zdarzenia, r.korekta_srodka, r.korekta_srodka_id "
        "FROM roznica_kursowa AS r LEFT JOIN kpir_wpis AS w ON w.id = r.kpir_wpis_id "
        "WHERE r.faktura_zakupu_id = ? ORDER BY r.id",
        (faktura_zakupu_id,),
    ).fetchall()
    # Rozdział zapłaty na faktury zakupu (`wyciag_pozycja_przypisanie_zakup`) nie ma `faktura_zakupu_id` na pozycji, więc
    # rozpięcie go tutaj zostawiłoby przydział przy wycofanej fakturze. Odmowa przed pierwszym zapisem.
    rozdzielone = [
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT pozycja_id FROM wyciag_pozycja_przypisanie_zakup WHERE faktura_zakupu_id = ? ORDER BY pozycja_id",
            (faktura_zakupu_id,),
        ).fetchall()
    ]
    if rozdzielone:
        inne = conn.execute(
            "SELECT DISTINCT f.numer_faktury FROM wyciag_pozycja_przypisanie_zakup AS p "
            "JOIN faktura_zakupu AS f ON f.id = p.faktura_zakupu_id "
            "WHERE p.pozycja_id IN (SELECT pozycja_id FROM wyciag_pozycja_przypisanie_zakup WHERE faktura_zakupu_id = ?) "
            "AND p.faktura_zakupu_id <> ? ORDER BY f.numer_faktury",
            (faktura_zakupu_id, faktura_zakupu_id),
        ).fetchall()
        zdanie_innych = f" Ten sam przelew rozdzielono też na: {', '.join(r[0] for r in inne)}." if inne else ""
        ids_pozycji = ", ".join(str(p) for p in rozdzielone)
        raise NieprawidloweDaneError(
            f"Faktura {numer} jest opłacona rozdzielonym przelewem (pozycje wyciągu id {ids_pozycji}).{zdanie_innych} "
            "Nic nie wycofano: przydział zostałby przy wycofanej fakturze. Cofnięcie rozdziału "
            "`bank cofnij-rozdzial-zakupu --pozycja ID` zdejmuje przydziały wszystkich faktur z tego przelewu, więc po nim "
            "trzeba rozdzielić przelew ponownie na pozostałe faktury (`bank rozdziel-zakupu --pozycja ID`).",
            kod="rejestr_vat.dostawa_art17_anulowanie",
        )
    # Storno idzie w miesiącu późniejszej z dat: wycofania albo wpisu KPiR. Wpis zakupu zapłaconego przed fakturą
    # idzie z datą faktury (`_data_wpisu`), więc datą wpisu jest data zdarzenia wpisu, a nie zapłaty.
    # Daty storn liczymy i sprawdzamy przed pierwszym zapisem, żeby zamknięty miesiąc odmówił całej operacji,
    # a nie zostawił część storn w KPiR.
    dni_storn = {
        roznica_id: max(dzien, date.fromisoformat(data_wpisu))
        for roznica_id, _, wpis_id, data_wpisu, _, _ in roznice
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
    for roznica_id, pozycja_id, wpis_id, _, korekta, srodek_id in roznice:
        if wpis_id is not None:
            dzien_storna = dni_storn[roznica_id]
            kol10, kol15, lp_wpisu, rok_wpisu = conn.execute(
                "SELECT kol10_pozostale_przychody, kol15_pozostale_wydatki, lp, rok FROM kpir_wpis WHERE id = ?",
                (wpis_id,),
            ).fetchone()
            zero = Decimal("0")
            # Koszt storna dzieli pulę kosztów miesiąca ze storno zakupu, więc nie schodzi poniżej zera.
            kpir_model.zaksieguj_storno_roznicy_kursowej(
                conn,
                rok=dzien_storna.year,
                miesiac=dzien_storna.strftime("%Y-%m"),
                data_zdarzenia=dzien_storna,
                numer_dowodu=numer,
                opis=f"Storno różnicy kursowej wpisu Lp. {lp_wpisu} z {rok_wpisu}: {opis_wycofania}",
                kol10=zero - Decimal(kol10),
                koszt=Decimal(kol15),
            )
            daty_storn.append(dzien_storna)
        # Korekta wartości środka schodzi o kwotę zapisaną w wierszu, nie o ponownie policzoną różnicę.
        if srodek_id is not None:
            srodki_trwale.zdejmij_korekte_roznicy_kursowej(conn, srodek_id=srodek_id, kwota=Decimal(korekta))
        # Wiersz różnicy ma unikatowe `pozycja_id`, więc zostaje usunięty, a nie zostawiony przy nierozliczonej pozycji.
        conn.execute("DELETE FROM roznica_kursowa WHERE id = ?", (roznica_id,))
        dziennik.zapisz(
            conn,
            operacja="roznica_kursowa_usunieta_przy_wycofaniu",
            encja="roznica_kursowa",
            encja_id=roznica_id,
            dane_przed={"pozycja_id": pozycja_id, "kpir_wpis_id": wpis_id, "faktura_zakupu_id": faktura_zakupu_id},
        )
    for pozycja_id, _, _ in pozycje:
        conn.execute(
            "UPDATE wyciag_pozycja SET faktura_zakupu_id = NULL, pewnosc_dopasowania = NULL, zaplata_mpp = NULL, "
            "data_zlecenia = NULL "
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


def wycofaj_zakup_poza_ksef(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_zakupu_id: int,
    data_storna: str,
    powod: str,
    rodzaj: str,
    potwierdzam_inny_rok: bool = False,
) -> str:
    """Wycofuje zakup spoza KSeF po zapisie, po id faktury zakupu: dostawę towaru z art. 17 ust. 1 pkt 5 albo import
    usług (także od podatnika nieczynnego, który nie ma wierszy rejestru). Dwa skutki w jednej transakcji: wiersze
    rejestru VAT (jeśli są) i faktura dostają znacznik anulowania z powodem i datą, a KPiR dostaje storno kosztu
    w miesiącu `data_storna`. Korekty kosztu VAT z dziennika tej faktury (`ustaw_odliczenie`) stornują się
    w tym samym miesiącu z przeciwną kwotą. Przypisane pozycje wyciągu wracają do nierozliczonych
    (`_rozepnij_zaplaty`), a różnice kursowe z nich stornują się w KPiR w miesiącu późniejszej z dat: wycofania
    albo zapłaty. Po zapisie eksport zakupu za rok dostawy i za rok storna jest zapisany od nowa. Ta sama funkcja co
    `rejestr-vat dostawa-art17-anuluj`, `rejestr-vat import-uslug-anuluj`, okno i strona.

    `rodzaj` to polecenie, z którego przyszło wycofanie (`RODZAJ_DOSTAWA_ART17` albo `RODZAJ_IMPORT_USLUG`). Rodzaj
    niezgodny z fakturą odmawia przed zapisem i wskazuje właściwe polecenie.

    Odmowy, bez zapisu: pusty powód, zła data, faktura spoza KSeF, która nie jest dostawą z art. 17 ani importem
    usług (faktura VAT RR, faktura z KSeF), rodzaj niezgodny z fakturą, zakup już wycofany, data przed wystawieniem
    faktury, zamknięty miesiąc storna lub storna różnicy kursowej, zamknięty miesiąc obowiązku VAT, faktura w
    ewidencji środków trwałych, brak daty obowiązku bez wiersza rejestru VAT (nie ma miesiąca do wycofania).
    Złożony JPK za okres zakupu nie blokuje wycofania: tak jak przy anulowaniu przemieszczenia komunikat mówi,
    że trzeba wysłać korektę ewidencji (art. 109 ust. 3e ustawy o VAT). Import bez wiersza rejestru (podatnik
    nieczynny) zamiast JPK wskazuje korektę VAT-9M."""
    from eliczydlo.core.plik_wyniku import zapisz_wpis_z_plikiem
    from eliczydlo.ksef import pull as ksef_pull

    powod_tekst = (powod or "").strip()
    if not powod_tekst:
        raise NieprawidloweDaneError(
            "Podaj powód wycofania zakupu: wpis trafi do rejestru VAT i do dziennika zdarzeń.",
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
                "SELECT numer_faktury, data_wystawienia, data_obowiazku, art17_dostawa, anulowano_data, "
                "zrodlo, kraj_dostawcy, podatek_import_pln FROM faktura_zakupu WHERE id = ?",
                (faktura_zakupu_id,),
            ).fetchone()
            if wiersz is None or wiersz[5] != "poza_ksef" or not (wiersz[3] == 1 or (wiersz[6] or "PL") != "PL"):
                raise NieprawidloweDaneError(
                    f"Faktura zakupu id={faktura_zakupu_id} nie jest dostawą z art. 17 ust. 1 pkt 5 ani importem usług "
                    "spoza KSeF. Nic nie wycofano.",
                    kod="rejestr_vat.dostawa_art17_anulowanie",
                )
            numer, wystawiona, obowiazek, art17, anulowano, _, _, podatek = wiersz
            # Niewycofana nota korygująca zostaje w rejestrze i w JPK, a pierwotna by zniknęła: najpierw wycofuje się notę.
            noty = conn.execute(
                "SELECT id, numer_faktury FROM faktura_zakupu WHERE koryguje_faktura_zakupu_id = ? "
                "AND anulowany_powod IS NULL ORDER BY id",
                (faktura_zakupu_id,),
            ).fetchall()
            if noty:
                opis_not = ", ".join(f"id={n[0]} ({n[1]})" for n in noty)
                raise NieprawidloweDaneError(
                    f"Faktura zakupu id={faktura_zakupu_id} ma niewycofaną notę korygującą: {opis_not}. "
                    "Najpierw wycofaj notę, potem pierwotną. Nic nie wycofano.",
                    kod="rejestr_vat.korekta_importu_wycofana_pierwotna",
                )
            opis = "dostawa" if art17 == 1 else "import usług"
            opis_wycofania = "dostawa wycofana" if art17 == 1 else "import usług wycofany"
            rodzaj_faktury = RODZAJ_DOSTAWA_ART17 if art17 == 1 else RODZAJ_IMPORT_USLUG
            if rodzaj != rodzaj_faktury:
                wlasciwe, jest, przycisk, sekcja = (
                    (
                        "dostawa-art17-anuluj",
                        "dostawą z art. 17 ust. 1 pkt 5",
                        "Wycofaj dostawę art. 17…",
                        "Wycofanie dostawy z art. 17",
                    )
                    if art17 == 1
                    else (
                        "import-uslug-anuluj",
                        "importem usług",
                        "Wycofaj import usług…",
                        "Wycofanie importu usług",
                    )
                )
                raise NieprawidloweDaneError(
                    f"Faktura {numer} jest {jest}, więc wycofuje się ją poleceniem `rejestr-vat {wlasciwe}`, "
                    f"w oknie przyciskiem „{przycisk}”, a na stronie w sekcji „{sekcja}”. Nic nie wycofano.",
                    kod="rejestr_vat.rodzaj_wycofania",
                )
            if anulowano is not None:
                kto, koncowka = ("Dostawa", "a") if art17 == 1 else ("Import usług", "y")
                raise NieprawidloweDaneError(
                    f"{kto} z faktury {numer} jest już wycofan{koncowka} (od {anulowano}). Nic nie wycofano.",
                    kod="rejestr_vat.dostawa_art17_anulowanie",
                )
            if dzien < date.fromisoformat(wystawiona):
                raise NieprawidloweDaneError(
                    f"Data wycofania {dzien.isoformat()} jest przed wystawieniem faktury {numer} ({wystawiona}). "
                    "Nic nie wycofano.",
                    kod="rejestr_vat.dostawa_art17_anulowanie",
                )
            # Miesiąc VAT bierze się z daty obowiązku faktury, a gdy jej nie ma (pusta po zapisie), z okresu wiersza
            # `rejestr_vat_import_uslug`, jak w `ustaw_odliczenie`. Bez obu nie ma miesiąca do wycofania.
            okres_wiersza_importu = conn.execute(
                "SELECT okres FROM rejestr_vat_import_uslug WHERE faktura_zakupu_id = ?", (faktura_zakupu_id,)
            ).fetchone()
            if obowiazek is not None:
                okres_vat = obowiazek[:7]
            elif okres_wiersza_importu is not None:
                okres_vat = okres_wiersza_importu[0]
            else:
                raise NieprawidloweDaneError(
                    f"Faktura {numer} nie ma daty obowiązku VAT i nie ma wiersza rejestru importu usług, "
                    "więc nie wiadomo, w którym miesiącu wycofać. Nic nie wycofano.",
                    kod="rejestr_vat.dostawa_art17_anulowanie",
                )
            if czy_miesiac_zamkniety(cfg, conn, okres_storna):
                raise NieprawidloweDaneError(
                    f"Miesiąc {okres_storna} w KPiR jest zamknięty, więc storno kosztu nie może się w nim wpisać. "
                    "Program nie otwiera zamkniętego miesiąca. Omyłkę koryguje się w miesiącu zakupu, "
                    "nie wycofaniem z inną datą. Nic nie wycofano.",
                    kod="kpir.miesiac_zamkniety",
                )
            # Storno w innym roku niż zakup to pomyłka rocznego rozliczenia: program odmawia, chyba że właściciel
            # potwierdzi ją jawnie. Rok i miesiąc zakupu to wpis KPiR, który księguje koszt (dziennik `ksiegowanie_faktury_zakupu`).
            wpis_zakupu = conn.execute(
                "SELECT k.rok, k.miesiac FROM dziennik_zdarzen d "
                "JOIN kpir_wpis k ON k.id = json_extract(d.dane_po, '$.kpir_wpis_id') "
                "WHERE d.operacja = 'ksiegowanie_faktury_zakupu' AND d.encja = 'kpir_wpis' "
                "AND json_extract(d.dane_po, '$.faktura_zakupu_id') = ?",
                (faktura_zakupu_id,),
            ).fetchone()
            zdanie_miesiaca = ""
            if wpis_zakupu is not None:
                rok_zakupu, miesiac_zakupu = int(wpis_zakupu[0]), str(wpis_zakupu[1])
                if dzien.year != rok_zakupu and not potwierdzam_inny_rok:
                    raise NieprawidloweDaneError(
                        f"Storno z {dzien.isoformat()} wpadnie w inny rok ({dzien.year}) niż zakup z faktury {numer} "
                        f"(KPiR {rok_zakupu}). Omyłkę koryguje się w miesiącu zakupu, a nie innym rokiem. "
                        "Jeśli to właściwe, potwierdź to świadomie. Nic nie wycofano.",
                        kod="rejestr_vat.dostawa_art17_inny_rok",
                    )
                if miesiac_zakupu != okres_storna and not czy_miesiac_zamkniety(cfg, conn, miesiac_zakupu):
                    zdanie_miesiaca = (
                        f" Omyłkę w zakupie koryguje się w miesiącu zakupu {miesiac_zakupu} (art. 22 ust. 7c ustawy o PIT), "
                        f"a storno wpisane w {okres_storna} tylko ją równoważy."
                    )
            # Wycofanie to omyłka w ewidencji, a omyłkę koryguje się w jej miesiącu: wiersze rejestru leżą w miesiącu
            # obowiązku VAT, więc zamknięty miesiąc odmawia tak jak przy dokumencie WEW.
            # Wiersz rejestru VAT wchodzi do JPK. Import podatnika nieczynnego nie ma wiersza, a jego podatek idzie do VAT-9M,
            # więc odmowa w zamkniętym miesiącu wskazuje tę deklarację, nie JPK. Usługa zwolniona u usługodawcy nie ma ani
            # wiersza, ani podatku: odmowa też obowiązuje, bez wskazania VAT-9M.
            ma_wiersz = art17 == 1 or okres_wiersza_importu is not None
            if ma_wiersz:
                _wymagaj_otwartego_miesiaca(
                    cfg, conn, okres_vat, f"Wycofanie zakupu ({opis})", jpk=True, vat_ue=False, wycofanie=True
                )
            elif podatek is not None:
                _wymagaj_otwartego_miesiaca(
                    cfg, conn, okres_vat, f"Wycofanie zakupu ({opis})", jpk=False, vat_ue=False, vat_9m=True,
                    wycofanie=True,
                )
            else:
                _wymagaj_otwartego_miesiaca(
                    cfg, conn, okres_vat, f"Wycofanie zakupu ({opis})", jpk=False, vat_ue=False, wycofanie=True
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
                cfg, conn, faktura_zakupu_id=faktura_zakupu_id, numer=numer, dzien=dzien, opis_wycofania=opis_wycofania
            )
            gotowka = tuple(
                (r[0], r[1], r[2])
                for r in conn.execute(
                    "SELECT id, data, kwota FROM zaplata_bez_rachunku WHERE faktura_zakupu_id = ? ORDER BY id",
                    (faktura_zakupu_id,),
                ).fetchall()
            )
            # Korekty kosztu VAT z tej faktury (`ustaw_odliczenie`) stornują się z przeciwnym znakiem, bo zakup znika
            # z KPiR razem z VAT, który w nim był. Idą przed storno zakupu: storno zdejmuje koszt zapisany przy zakupie,
            # a najpierw wraca VAT, który korekta zdjęła z kosztu. Inaczej storno zdjąłby za mało i zostałby fikcyjny
            # przychód. Suma zero to brak korekt i brak wpisu.
            korekty_vat = conn.execute(
                "SELECT json_extract(dane_po, '$.kwota_vat') FROM dziennik_zdarzen "
                "WHERE operacja = 'korekta_kosztu_vat_po_utracie' AND encja = 'kpir_wpis' "
                "AND json_extract(dane_po, '$.faktura_zakupu_id') = ?",
                (faktura_zakupu_id,),
            ).fetchall()
            suma_korekt_vat = sum((Decimal(k[0]) for k in korekty_vat), Decimal("0"))
            if suma_korekt_vat != Decimal("0"):
                kpir_model.zaksieguj_korekte_kosztu_vat(
                    conn,
                    rok=dzien.year,
                    miesiac=okres_storna,
                    data_zdarzenia=dzien,
                    kwota_vat=-suma_korekt_vat,
                    opis=f"Storno korekty kosztu VAT z faktury {numer}",
                    faktura_zakupu_id=faktura_zakupu_id,
                )
            kpir_model.zaksieguj_storno_zakupu(
                conn, faktura_zakupu_id=faktura_zakupu_id, data_zdarzenia=dzien, opis_wycofania=opis_wycofania
            )
            towar_art17.anuluj_dostawe(conn, faktura_zakupu_id=faktura_zakupu_id, powod=powod_tekst, data=dzien)
            # Indeks faktur zakupu pokazuje wycofaną fakturę w polu stanu, więc idzie w tej samej transakcji.
            zapisz_wpis_z_plikiem(
                conn,
                operacja="faktura_zakupu_wycofana_art17",
                encja="faktura_zakupu",
                encja_id=faktura_zakupu_id,
                sciezka=ksef_pull.sciezka_csv(cfg),
                bajty=ksef_pull.csv_faktur_zakupu(cfg, conn),
                dane_po={"anulowany_powod": powod_tekst, "anulowano_data": dzien.isoformat()},
            )
            if ma_wiersz:
                uwaga = _uwaga_korekt(conn, okres_vat, jpk=True, vat_ue=False)
            elif podatek is not None:
                uwaga = _ZDANIE_VAT_9M.format(okres=okres_vat)
            else:
                uwaga = None
        # Wycofany wiersz znika z eksportu zakupu (`anulowany_powod IS NULL`), więc plik za rok dostawy i za rok
        # storna trzeba zapisać od nowa, zanim wołający dostanie komunikat.
        # Rozpięta pozycja wyciągu ma wyzerowane `faktura_zakupu_id` i `pewnosc_dopasowania`, a obie kolumny są w
        # `wyciagi-{rok}.csv`, więc wyciągi regenerują się tylko wtedy. Każdy plik ma własną próbę (`uslugi.bank`).
        _pliki, ostrzezenie = uslugi_bank.eksportuj_po_zapisie(
            cfg,
            conn,
            tuple(sorted({int(okres_vat[:4]), dzien.year, *(d.year for d in daty_storn)})),
            wyciagi=bool(pozycje),
        )
        zdanie_eksportu = f" {ostrzezenie}" if ostrzezenie else ""
    zaplaty = _opis_rozpietych_zaplat(pozycje, gotowka)
    if daty_storn:
        zaplaty += f" Różnica kursowa z zapłaty stornowana w KPiR: {len(daty_storn)} wpis(y)."
    zaplaty += zdanie_miesiaca
    # Import bez wiersza rejestru (podatnik nieczynny) nie ma czego oznaczać, więc komunikat o wierszach go pomija.
    wiersze = f" Wiersze rejestru VAT za {okres_vat} oznaczone," if art17 == 1 or okres_wiersza_importu else ""
    return _dopisz_uwage(
        f"Wycofano {'dostawę' if art17 == 1 else 'import usług'} z faktury {numer}:{wiersze} "
        f"storno kosztu w KPiR w {okres_storna}.{zaplaty}{zdanie_eksportu}",
        uwaga,
    )


def anuluj_call_off(conn: sqlite3.Connection, *, kontekst: Kontekst, call_off_id: int, powod: str) -> str:
    """Anuluje wysyłkę call-off bez żywych przejęć, powrotów i WDT. Korekta dotyczy miesiąca wysyłki (VAT-UE, grupa 4), nie JPK.
    Ta sama funkcja co `rejestr-vat call-off anuluj`."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            rv_przemieszczenia.anuluj_call_off(conn, call_off_id=call_off_id, powod=powod)
            miesiac = conn.execute(
                "SELECT substr(data_wysylki, 1, 7) FROM rejestr_vat_call_off WHERE id = ?", (call_off_id,)
            ).fetchone()[0]
            uwaga = _uwaga_korekt(conn, miesiac, jpk=False, vat_ue=True)
    return _dopisz_uwage(f"Anulowano wysyłkę call-off {call_off_id}.", uwaga)


def anuluj_zdarzenie_call_off(conn: sqlite3.Connection, *, kontekst: Kontekst, zdarzenie_id: int, powod: str) -> str:
    """Anuluje przejęcie albo powrót z wysyłki call-off. Korekta dotyczy tylko powrotu: jego pozycja VAT-UE
    (grupa 4, flaga 2) przypada na miesiąc powrotu. Ta sama funkcja co `rejestr-vat call-off anuluj-zdarzenie`."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            rv_przemieszczenia.anuluj_zdarzenie_call_off(conn, zdarzenie_id=zdarzenie_id, powod=powod)
            rodzaj, data = conn.execute(
                "SELECT rodzaj, data FROM rejestr_vat_call_off_zdarzenie WHERE id = ?", (zdarzenie_id,)
            ).fetchone()
            uwaga = _uwaga_korekt(conn, data[:7], jpk=False, vat_ue=True) if rodzaj == "powrot" else None
    return _dopisz_uwage(f"Anulowano zdarzenie {zdarzenie_id} ({rodzaj}) wysyłki call-off.", uwaga)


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
    na ten dzień jak przy każdym WDT. Zdanie o korekcie JPK i VAT-UE za okres WDT dopisuje się, gdy plik jest złożony.
    Ta sama funkcja co `rejestr-vat wylaczenie ustanie`, okno i strona."""
    dzien = _data_przemieszczenia(na_dzien, "Dzień ustania")
    with operacja(conn, kontekst):
        with transakcja(conn):
            _wymagaj_czynnego_vat(cfg, conn, dzien, "WDT z ustania wyłączenia")
            id_przem, numer = rv_przemieszczenia.ustanie_wylaczenia(
                conn, dowod=dowod, data=dzien, nr_vat_ue=nr_vat_ue
            )
            _wymagaj_otwartego_wdt(cfg, conn, id_przem, f"WDT {numer} z ustania wyłączenia")
            uwaga = _uwaga_korekt_przemieszczenia(conn, id_przem)
    return _dopisz_uwage(
        f"Ustanie wyłączenia {dowod.strip()}: WDT {numer} z dnia {dzien.isoformat()}, okres {dzien.strftime('%Y-%m')}.",
        uwaga,
    )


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
