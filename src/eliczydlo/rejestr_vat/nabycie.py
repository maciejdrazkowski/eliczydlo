"""Nabycie towarów z państwa UE (WNT), import towarów rozliczany w deklaracji
(art. 33a ustawy o VAT) i dowody wywozu dla dostaw ze stawką 0 %.

Wiersz nabycia powstaje z ręcznie wpisanych danych dokumentu (faktura dostawcy
z UE, zgłoszenie celne): program nie ma źródła tych dokumentów w KSeF. Każdy
wiersz wpisuje się po obu stronach rejestru VAT: sprzedażowej (K_23/K_24 dla
WNT, K_25/K_26 dla importu) i zakupowej (K_42/K_43, według prawa do odliczenia wybranego przy zapisie).
Oba wiersze czyta `jpk.dane` z tej samej tabeli, więc kwoty nie mogą się
rozjechać.

Moduł niczego nie zgaduje: brak kursu NBP i tabeli, numeru VAT UE dostawcy
z WNT, stawki spoza 23/8/5 albo dowodu wywozu to odmowa z komunikatem.
Kurs dla waluty obcej podaje użytkownik (z tabeli A z dnia poprzedzającego
obowiązek, art. 31a ustawy o VAT); program nie ma dostępu do NBP.

Dowód wywozu: dostawa WDT albo eksportu wykazywana jest ze stawką 0 % w okresie,
w którym dowód przyszedł przed terminem deklaracji za ten okres (art. 42 ust. 1 pkt 2,
art. 41 ust. 6 ustawy o VAT). Dowód WDT po tym terminie wykazuje się korektą za okres
powstania obowiązku (art. 42 ust. 12a). Bez dowodu WDT i eksport idą do okresu następnego
(art. 42 ust. 12, art. 41 ust. 7), a gdy dowodu nie ma także tam, wykazuje się je ze stawką
krajową.
JPK za okres powstaje zawsze; pozycje, których nie wolno wykazać, nie wchodzą do niego.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal, NamedTuple

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik as core_dziennik
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury.model import KLUCZE_STAWEK_VAT
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki.momenty import obowiazek_wdt, okres_miesieczny
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.rejestr_vat.import_uslug import POLA_IMPORTU_TOWAROW, POLA_WNT, klasyfikuj_dostawce, sprawdz_kasowy_zakup
from eliczydlo.terminarz.model import przesun_na_dzien_roboczy

RodzajNabycia = Literal["WNT", "IMP"]
RodzajDowodu = Literal["WDT", "EKS"]

#: Stawka 0 % wymagająca dowodu, po rodzaju dowodu (stawki faktury sprzedaży).
_STAWKA_DOWODU: dict[str, str] = {"WDT": "0 WDT", "EKS": "0 EX"}


_GROSZ = Decimal("0.01")
_STO = Decimal("100")
_TABELA_NBP = re.compile(r"\d{1,3}/A/NBP/\d{4}")
_KOD_WALUTY = re.compile(r"[A-Z]{3}")

#: Wartość w kolumnie `nr_kontrahenta` importu: zgłoszenie celne nie niesie
#: numeru identyfikacyjnego dostawcy, a pole w JPK jest wymagane.
NR_KONTRAHENTA_IMPORTU = "BRAK"


def zdanie_o_korekcie_jpk(okres: str, *, wysylka_z_programu: bool) -> str:
    """Zdanie o korekcie JPK za `okres`: jedno dla odmowy i dla uwagi. Reguła jak w `rv._polecenia_okresu`: `jpk wyslij`
    tylko tam, gdzie program wysyła sam, bo bramka przyjmuje dane autoryzujące tylko od osoby fizycznej."""
    polecenia = rv._polecenia_okresu(okres, wysylka_z_programu=wysylka_z_programu)
    if wysylka_z_programu:
        return f"Za {okres} wygeneruj JPK jeszcze raz i wyślij go: {polecenia}."
    return f"Za {okres} wygeneruj JPK jeszcze raz: {polecenia}. Plik korekty podpisuje się i wysyła poza programem."


@dataclass(frozen=True)
class WynikNabycia:
    id: int
    okres: str
    netto_pln: Decimal
    podatek_pln: Decimal
    vat_do_odliczenia_pln: Decimal | None
    srodek_trwaly: bool | None = None
    #: Okres wiersza ma złożony JPK: wpis dotrze do pliku dopiero korektą ewidencji.
    zlozony_okres: bool = False
    #: Program wysyła korektę JPK sam, więc zdanie podaje `jpk wyslij`.
    wysylka_z_programu: bool = False

    @property
    def uwaga_jpk(self) -> str:
        """Zdanie za okresem ze złożonym JPK (pusty, gdy okres otwarty). Ten sam tekst w wierszu poleceń, oknie i na stronie."""
        if not self.zlozony_okres:
            return ""
        return (
            f" Za {self.okres} złożono JPK: wpis dotrze do pliku dopiero korektą ewidencji w ciągu 14 dni "
            "(art. 109 ust. 3e ustawy o VAT). "
            + zdanie_o_korekcie_jpk(self.okres, wysylka_z_programu=self.wysylka_z_programu)
        )

    @property
    def kolumna_netto(self) -> str:
        """K_40 dla środka trwałego, K_42 dla pozostałych (tak jak w `jpk.dane`, który buduje wiersz zakupu)."""
        return "K_40" if self.srodek_trwaly else "K_42"

    @property
    def kolumna_vat(self) -> str:
        """K_41 dla środka trwałego, K_43 dla pozostałych (tak jak w `_zapisz`)."""
        return "K_41" if self.srodek_trwaly else "K_43"

    @property
    def opis_odliczenia(self) -> str:
        """Zdanie o VAT wchodzącym do K_43 (albo K_41) po zapisie. Ten sam tekst w wierszu poleceń, oknie i na stronie."""
        if self.vat_do_odliczenia_pln is None:
            return f"bez prawa do odliczenia, {self.kolumna_vat} pusty"
        return f"do odliczenia {self.vat_do_odliczenia_pln} zł ({self.kolumna_vat})"


@dataclass(frozen=True)
class WierszNabycia:
    """Wiersz `rejestr_vat_nabycie_towarow` odczytany do JPK i VAT-UE."""

    id: int
    okres: str
    rodzaj: str
    kod_kraju_tin: str | None
    nr_kontrahenta: str
    nazwa_kontrahenta: str
    dowod: str
    data_wystawienia: str
    netto_pln: Decimal
    podatek_pln: Decimal
    #: None dla wiersza zapisanego przed wyborem prawa (migracja 0206); JPK za jego okres odmawia.
    prawo_do_odliczenia: str | None
    #: VAT wchodzący do K_43; None przy prawie 'brak'.
    vat_do_odliczenia_pln: Decimal | None
    #: None dla wiersza sprzed wyboru (migracja 0321); JPK za jego okres odmawia.
    srodek_trwaly: bool | None


def _zaokr(kwota: Decimal) -> Decimal:
    return kwota.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _bool_na_kolumne(wartosc: bool | None) -> int | None:
    return None if wartosc is None else int(wartosc)


#: Prawo do odliczenia VAT z nabycia (art. 86 i 90 ustawy o VAT). Wybiera je człowiek przy zapisie;
#: `czesciowe` wymaga proporcji w przedziale (0, 1) i mnoży wyłącznie kwotę VAT.
PRAWA_DO_ODLICZENIA = ("pelne", "czesciowe", "brak")


def _vat_do_odliczenia(
    prawo: rv.PrawoDoOdliczenia | None, proporcja: Decimal | None, podatek: Decimal
) -> Decimal | None:
    """VAT wchodzący do K_43 po prawie do odliczenia; None, gdy prawa nie ma.

    Netto do K_42 idzie zawsze w pełnej wysokości, jak przy zakupie (rejestr_vat/README.md).
    Brak wyboru to odmowa, nie wartość domyślna."""
    if prawo is None or prawo not in PRAWA_DO_ODLICZENIA:
        raise NieprawidloweDaneError(
            "Wybierz prawo do odliczenia VAT: pełne, częściowe z proporcją albo brak (art. 86 i 90 ustawy o VAT).",
            kod="rejestr_vat.nabycie_odliczenie",
        )
    if prawo == "czesciowe":
        if proporcja is None or not (Decimal("0") < proporcja < Decimal("1")):
            raise NieprawidloweDaneError(
                "Częściowe prawo do odliczenia wymaga proporcji w przedziale (0, 1): 0,5 dla pojazdu z art. 86a, "
                "proporcja z art. 90 dla pozostałych towarów.",
                kod="rejestr_vat.nabycie_odliczenie",
            )
    elif proporcja is not None:
        raise NieprawidloweDaneError(
            "Proporcja ma sens wyłącznie przy częściowym prawie do odliczenia.",
            kod="rejestr_vat.nabycie_odliczenie",
        )
    if prawo == "brak":
        return None
    # Ten sam podział VAT co przy zakupie (`model.vat_nieodliczony`): odliczone to reszta po wyjęciu niepodlegającej odliczeniu.
    return podatek - rv.vat_nieodliczony(podatek, prawo, proporcja)


def _odliczenie_lub_zero(prawo: rv.PrawoDoOdliczenia | None, proporcja: Decimal | None, podatek: Decimal) -> Decimal:
    """VAT do odliczenia z tej samej funkcji co zapis, a brak prawa i `brak` to zero. Służy do porównania zmiany."""
    if prawo is None or prawo == "brak":
        return Decimal("0")
    vat = _vat_do_odliczenia(prawo, proporcja, podatek)
    return Decimal("0") if vat is None else vat


def _opcja_daty_nabycia(rodzaj: str, *, zmiana: bool) -> str:
    """Gdzie podać datę zapłaty, gdy jej brak. Tekst odmowy, więc wskazuje polecenie, które wykonuje zapis albo zmianę."""
    pole = "pole „Data zapłaty całości (metoda kasowa)” w oknie i na stronie"
    if zmiana:
        return (
            "Gdy zakup jest już zapłacony, podaj datę zapłaty: --data-zaplaty RRRR-MM-DD w poleceniu "
            f"rejestr-vat nabycie-odliczenie, albo {pole}."
        )
    polecenie = "nabycie-wnt" if rodzaj == "WNT" else "nabycie-import"
    return (
        "Gdy zakup jest już zapłacony, podaj datę zapłaty: --data-zaplaty RRRR-MM-DD "
        f"w poleceniu rejestr-vat {polecenie}, albo {pole}."
    )


_ODLICZENIE_DO_WYBORU = "pelne|pojazd-50|proporcja-art90|brak"


def _odliczenie_pierwszej_stawki(pierwsza: _PierwszaStawka) -> str:
    """Wartość `--odliczenie` z wiersza pierwszej stawki. Zapisany udział pojazdu wygrywa z prawem: wiersz z proporcją 0
    ma prawo `brak` i udział 0,5, a rada ma mówić `pojazd-50`, bo inaczej gubi udział. Częściowe bez udziału to
    `proporcja-art90`. Udział `nieznany` (wiersz sprzed migracji 0452) i brak prawa (sprzed migracji 0206) nie mają
    wartości do przepisania, więc wybiera ją człowiek. Druga stawka ma to samo prawo i udział (inaczej odmowa `inne`),
    więc wybór pierwszej jest wyborem dokumentu."""
    if pierwsza.prawo is None or pierwsza.udzial == "nieznany":
        return _ODLICZENIE_DO_WYBORU
    if pierwsza.udzial is not None:
        return "pojazd-50"
    if pierwsza.prawo == "czesciowe":
        return "proporcja-art90"
    return pierwsza.prawo


def _opcja_daty_pierwszej_stawki(pierwsza: _PierwszaStawka) -> str:
    """Pierwsza stawka dokumentu bez daty: datę dopisuje się na cały dokument poleceniem zmiany prawa, a nie na drugiej stawce.
    Polecenie niesie wybory z wiersza pierwszej stawki, a nie z drugiej: druga może mieć inny znacznik środka trwałego
    (K_40/K_41 i K_42/K_43), który zmiana pierwszej stawki by przestawiła. Każde zdanie kończy się kropką i stoi osobno,
    więc tekst wstawiony w odmowę nie skleja się z jej zdaniem o wpisaniu zakupu."""
    odliczenie = _odliczenie_pierwszej_stawki(pierwsza)
    srodek = "tak|nie" if pierwsza.srodek_trwaly is None else ("tak" if pierwsza.srodek_trwaly else "nie")
    zdania = [
        f"Najpierw podaj datę zapłaty pierwszej stawki poleceniem: rejestr-vat nabycie-odliczenie --id {pierwsza.id} "
        f"--odliczenie {odliczenie} --srodek-trwaly {srodek} --data-zaplaty RRRR-MM-DD.",
        "Data idzie na cały dokument, a dopiero potem wpisz drugą stawkę.",
        "Tak samo w oknie i na stronie: ekran VAT-UE, sekcja „Prawo do odliczenia nabycia zapisanego bez niego”.",
    ]
    if pierwsza.prawo is None or pierwsza.srodek_trwaly is None or pierwsza.udzial == "nieznany":
        zdania.append("Pierwsza stawka nie ma zapisanego pełnego wyboru, więc wybór podaje człowiek.")
    if odliczenie not in ("pelne", "brak"):
        zdania.append(
            "Jeśli pierwsza stawka była liczona szacunkiem (art. 90 ust. 8), dopisz do polecenia "
            "--proporcja-szacunkowa tej samej wartości."
        )
    return " ".join(zdania)


#: Stawki, z których liczy się VAT od nabycia: 23 i 8 z rejestru reguł, 5 jako stała (patrz
#: `faktury.model.procent_stawki`).
_STAWKI_Z_VAT = (*KLUCZE_STAWEK_VAT, "5")


def _stawka(stawka_vat: str) -> Decimal:
    if stawka_vat not in _STAWKI_Z_VAT:
        raise NieprawidloweDaneError(
            f"Stawka {stawka_vat!r} nie jest stawką podstawową ani obniżoną: wpisz 23, 8 albo 5 "
            "(stawka wynika z rodzaju towaru).",
            kod="rejestr_vat.nabycie_stawka",
        )
    return Decimal(stawka_vat)


def _netto_pln(
    kwota: Decimal, waluta: str, kurs: Decimal | None, tabela_nbp: str | None
) -> Decimal:
    if kwota <= 0:
        raise NieprawidloweDaneError("Kwota netto musi być większa od zera.", kod="rejestr_vat.nabycie_kwota")
    kod = (waluta or "").strip().upper()
    if kod == "PLN":
        if kurs is not None or tabela_nbp is not None:
            raise NieprawidloweDaneError(
                "Dokument w PLN nie ma kursu ani tabeli NBP: usuń je albo popraw walutę.",
                kod="rejestr_vat.nabycie_kurs",
            )
        return _zaokr(kwota)
    if not _KOD_WALUTY.fullmatch(kod):
        raise NieprawidloweDaneError(
            f"Waluta {waluta!r} to nie trzyliterowy kod ISO (np. EUR).", kod="rejestr_vat.nabycie_kurs"
        )
    if kurs is None or tabela_nbp is None:
        raise NieprawidloweDaneError(
            f"Dokument w {kod} wymaga kursu średniego NBP i numeru tabeli A z dnia poprzedzającego "
            "obowiązek (np. 4,3000 i 173/A/NBP/2026). Program nie ma dostępu do NBP i kursu "
            "nie zgaduje.",
            kod="rejestr_vat.nabycie_kurs",
        )
    if kurs <= 0:
        raise NieprawidloweDaneError("Kurs NBP musi być większy od zera.", kod="rejestr_vat.nabycie_kurs")
    if not _TABELA_NBP.fullmatch(tabela_nbp):
        raise NieprawidloweDaneError(
            f"Numer tabeli NBP {tabela_nbp!r} nie ma postaci „173/A/NBP/2026”.",
            kod="rejestr_vat.nabycie_kurs",
        )
    return _zaokr(kwota * kurs)


def _rowne(zapisane: str | None, nowe: Decimal | None) -> bool:
    if zapisane is None or nowe is None:
        return zapisane is None and nowe is None
    return Decimal(zapisane) == nowe


class _PierwszaStawka(NamedTuple):
    """Pierwszy wiersz dokumentu: id, data zapłaty zapisana na dokumencie (`None`, gdy jeszcze jej nie ma) i wybory
    z wiersza, które niesie polecenie `nabycie-odliczenie`: prawo, udział pojazdu i znacznik środka trwałego."""

    id: int
    data_zaplaty: date | None
    prawo: str | None
    udzial: str | None
    srodek_trwaly: int | None


def _sprawdz_dokument_z_innymi_stawkami(
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    nr_kontrahenta: str,
    dowod: str,
    data_wystawienia: date,
    data_obowiazku: date,
    waluta: str,
    kurs: Decimal | None,
    tabela_nbp: str | None,
    prawo_do_odliczenia: rv.PrawoDoOdliczenia | None,
    proporcja: Decimal | None,
    udzial_pojazdu: Decimal | str | None,
    data_zaplaty: date | None,
) -> _PierwszaStawka | None:
    """Druga stawka tego samego dokumentu idzie do tego samego wiersza JPK, więc musi mieć te same daty,
    walutę, kurs, prawo do odliczenia i datę zapłaty, gdy ją podano. Inne dane to dwa różne dokumenty pod jednym
    numerem: odmowa. Zwraca pierwszy wiersz, żeby druga stawka bez podanej daty wzięła datę zapisaną na nim. Gdy pierwszy
    wiersz daty nie ma, a druga ją podaje, odmowa wskazuje `nabycie-odliczenie`, bo datę dopisuje się na cały dokument."""
    wiersz = conn.execute(
        "SELECT id, data_wystawienia, data_obowiazku, waluta, kurs, tabela_nbp, prawo_do_odliczenia, "
        "proporcja_odliczenia, udzial_pojazdu, data_zaplaty, srodek_trwaly FROM rejestr_vat_nabycie_towarow "
        "WHERE rodzaj = ? AND nr_kontrahenta = ? AND dowod = ? AND koryguje_id IS NULL AND wycofane_dnia IS NULL "
        "LIMIT 1",
        (rodzaj, nr_kontrahenta, dowod),
    ).fetchone()
    if wiersz is None:
        return None
    zapisana = None if wiersz[9] is None else date.fromisoformat(wiersz[9])
    inne = (
        wiersz[1] != data_wystawienia.isoformat()
        or wiersz[2] != data_obowiazku.isoformat()
        or wiersz[3] != waluta
        or not _rowne(wiersz[4], kurs)
        or wiersz[5] != tabela_nbp
        or wiersz[6] != prawo_do_odliczenia
        or not _rowne(wiersz[7], proporcja)
        or wiersz[8] != (None if udzial_pojazdu is None else str(udzial_pojazdu))
        or (data_zaplaty is not None and zapisana is not None and zapisana != data_zaplaty)
    )
    if inne:
        raise NieprawidloweDaneError(
            f"Dokument {dowod} od kontrahenta {nr_kontrahenta} ma już wiersz z innymi datami, walutą, kursem, "
            "prawem do odliczenia albo datą zapłaty. Druga stawka tego dokumentu musi mieć te same dane.",
            kod="rejestr_vat.nabycie_dokument",
        )
    pierwsza = _PierwszaStawka(wiersz[0], zapisana, wiersz[6], wiersz[8], wiersz[10])
    if data_zaplaty is not None and zapisana is None:
        raise NieprawidloweDaneError(
            f"Pierwsza stawka dokumentu {dowod} od kontrahenta {nr_kontrahenta} nie ma daty zapłaty, więc druga nie "
            f"może jej mieć. CO ZROBIĆ: {_opcja_daty_pierwszej_stawki(pierwsza)} Nic nie zapisano.",
            kod="rejestr_vat.nabycie_dokument",
        )
    return pierwsza


def _pola_naleznego(rodzaj: str) -> str:
    """Pola JPK z należnym nabycia: WNT w K_23/K_24, import towarów w K_25/K_26 (jak w sprzedażowej stronie JPK)."""
    return POLA_WNT if rodzaj == "WNT" else POLA_IMPORTU_TOWAROW


def _zapisz(
    conn: sqlite3.Connection,
    *,
    rodzaj: RodzajNabycia,
    kod_kraju_tin: str | None,
    nr_kontrahenta: str,
    nazwa_kontrahenta: str,
    dowod: str,
    data_wystawienia: date,
    data_obowiazku: date,
    waluta: str,
    kwota: Decimal,
    stawka_vat: str,
    kurs: Decimal | None,
    tabela_nbp: str | None,
    prawo_do_odliczenia: rv.PrawoDoOdliczenia | None,
    proporcja: Decimal | None,
    koryguje_id: int | None = None,
    srodek_trwaly: bool | None,
    udzial_pojazdu: Decimal | str | None = None,
    potwierdzono_korekte_jpk: bool = False,
    zamyka_korekte: tuple[Decimal, Decimal] | None = None,
    data_zaplaty: date | None = None,
    wysylka_z_programu: bool = False,
) -> WynikNabycia:
    """Wiersz nabycia. Z `koryguje_id` to korekta: kwota dodatnia to wielkość zmniejszenia, wiersz niesie
    kwoty ujemne tej samej stawki, prawa i znacznika środka trwałego co nabycie pierwotne.

    Okres ze złożonym JPK (albo wysyłką bez wyniku) nie przyjmie nowego wiersza, bo urząd ma już plik bez niego.
    Bramka (`rv.jpk_blokuje_wiersz`) sprawdza się w tej samej transakcji co zapis. Wpis przechodzi dopiero po jawnym
    potwierdzeniu korekty ewidencji; wtedy wynik niesie `zlozony_okres`.

    `zamyka_korekte` to netto i VAT (złote) nocie, która zamyka kwotę w walucie do zera: wtedy nie liczą się z kwoty.

    `data_zaplaty` dotyczy dokumentu pierwotnego (korekta jej nie niesie). Bez podanej daty druga stawka bierze zapisaną
    na pierwszej; zapłata na metodzie kasowej decyduje, czy zakup z prawem do odliczenia wolno wpisać."""
    nazwa = (nazwa_kontrahenta or "").strip()
    if not nazwa:
        raise NieprawidloweDaneError("Podaj nazwę kontrahenta.", kod="rejestr_vat.nabycie_dane")
    dowod_n = (dowod or "").strip()
    if not dowod_n:
        raise NieprawidloweDaneError("Podaj numer dokumentu.", kod="rejestr_vat.nabycie_dane")
    stawka = _stawka(stawka_vat)
    netto_abs = _netto_pln(kwota, waluta, kurs, tabela_nbp)
    podatek_abs = _zaokr(netto_abs * stawka / _STO)
    if zamyka_korekte is not None:
        netto_abs, podatek_abs = zamyka_korekte
    vat_abs = _vat_do_odliczenia(prawo_do_odliczenia, proporcja, podatek_abs)
    znak = -1 if koryguje_id is not None else 1
    netto = netto_abs * znak
    podatek = podatek_abs * znak
    vat_do_odliczenia = None if vat_abs is None else vat_abs * znak
    okres = okres_miesieczny(data_obowiazku)
    kod_waluty = waluta.strip().upper()
    skuteczna_zaplata: date | None = None
    if koryguje_id is None:
        pierwsza = _sprawdz_dokument_z_innymi_stawkami(
            conn,
            rodzaj=rodzaj,
            nr_kontrahenta=nr_kontrahenta,
            dowod=dowod_n,
            data_wystawienia=data_wystawienia,
            data_obowiazku=data_obowiazku,
            waluta=kod_waluty,
            kurs=kurs,
            tabela_nbp=tabela_nbp,
            prawo_do_odliczenia=prawo_do_odliczenia,
            proporcja=proporcja,
            udzial_pojazdu=udzial_pojazdu,
            data_zaplaty=data_zaplaty,
        )
        if data_zaplaty is not None:
            skuteczna_zaplata = data_zaplaty
        else:
            skuteczna_zaplata = None if pierwsza is None else pierwsza.data_zaplaty
        # Korekta tylko zmniejsza VAT wiersza pierwotnego, więc tej reguły nie dotyczy.
        sprawdz_kasowy_zakup(
            conn,
            prawo=prawo_do_odliczenia,
            dzien_obowiazku=data_obowiazku,
            data_zaplaty=skuteczna_zaplata,
            pola_naleznego=_pola_naleznego(rodzaj),
            opcja_daty=(
                _opcja_daty_nabycia(rodzaj, zmiana=False)
                if pierwsza is None
                else _opcja_daty_pierwszej_stawki(pierwsza)
            ),
        )

    with transakcja(conn):
        zamkniety = rv.jpk_blokuje_wiersz(conn, okres)
        if zamkniety and not potwierdzono_korekte_jpk:
            raise NieprawidloweDaneError(
                f"Za okres {okres} złożono JPK (albo wysłano go bez wyniku), a nowy wiersz nabycia nie wejdzie do złożonego "
                "pliku. Nic nie zapisano. CO ZROBIĆ: potwierdź korektę ewidencji (`--potwierdzam-korekte-jpk` w wierszu "
                "poleceń, pole w oknie i na stronie) albo, jeśli nabycie jest błędne, wycofaj wpis i wpisz poprawnie. "
                "Korektę JPK za ten okres składa się w ciągu 14 dni (art. 109 ust. 3e ustawy o VAT). "
                + zdanie_o_korekcie_jpk(okres, wysylka_z_programu=wysylka_z_programu),
                kod="rejestr_vat.nabycie_okres_zlozony",
            )
        try:
            cur = conn.execute(
                """
                INSERT INTO rejestr_vat_nabycie_towarow (
                    okres, rodzaj, kod_kraju_tin, nr_kontrahenta, nazwa_kontrahenta, dowod,
                    data_wystawienia, data_obowiazku, waluta, kwota_waluty, kurs, tabela_nbp,
                    netto_pln, stawka_vat, podatek_pln,
                    prawo_do_odliczenia, proporcja_odliczenia, vat_do_odliczenia_pln, srodek_trwaly,
                    koryguje_id, udzial_pojazdu, data_zaplaty
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    okres, rodzaj, kod_kraju_tin, nr_kontrahenta, nazwa, dowod_n,
                    data_wystawienia.isoformat(), data_obowiazku.isoformat(), kod_waluty,
                    str(kwota * znak), str(kurs) if kurs is not None else None, tabela_nbp,
                    str(netto), stawka_vat, str(podatek),
                    prawo_do_odliczenia, str(proporcja) if proporcja is not None else None,
                    str(vat_do_odliczenia) if vat_do_odliczenia is not None else None,
                    _bool_na_kolumne(srodek_trwaly),
                    koryguje_id,
                    str(udzial_pojazdu) if udzial_pojazdu is not None else None,
                    skuteczna_zaplata.isoformat() if skuteczna_zaplata is not None else None,
                ),
            )
        except sqlite3.IntegrityError as blad:
            raise NieprawidloweDaneError(
                f"Dokument {dowod_n} od kontrahenta {nr_kontrahenta} ze stawką {stawka_vat} jest już w rejestrze "
                "nabyć. Drugi raz go nie dodaję.",
                kod="rejestr_vat.nabycie_duplikat",
            ) from blad
        core_dziennik.zapisz(
            conn,
            operacja="rejestr_vat_nabycie_zapisane",
            encja="rejestr_vat_nabycie_towarow",
            encja_id=cur.lastrowid,
            dane_po={
                "rodzaj": rodzaj,
                "dowod": dowod_n,
                "netto_pln": str(netto),
                "podatek_pln": str(podatek),
                "stawka_vat": stawka_vat,
                "prawo_do_odliczenia": prawo_do_odliczenia,
                "vat_do_odliczenia_pln": str(vat_do_odliczenia) if vat_do_odliczenia is not None else None,
                "srodek_trwaly": srodek_trwaly,
                "okres": okres,
                "data_obowiazku": data_obowiazku.isoformat(),
                "koryguje_id": koryguje_id,
                "waluta": kod_waluty,
                "kwota_waluty": str(kwota * znak),
                "kurs": str(kurs) if kurs is not None else None,
                "data_zaplaty": skuteczna_zaplata.isoformat() if skuteczna_zaplata is not None else None,
                # Potwierdzenie liczy się tylko przy zamkniętym okresie: bez niego wpis w ogóle by nie przeszedł.
                "potwierdzono_korekte_jpk": zamkniety and potwierdzono_korekte_jpk,
            },
        )
    return WynikNabycia(
        id=cur.lastrowid or 0,
        okres=okres,
        netto_pln=netto,
        podatek_pln=podatek,
        vat_do_odliczenia_pln=vat_do_odliczenia,
        srodek_trwaly=srodek_trwaly,
        zlozony_okres=zamkniety,
        wysylka_z_programu=wysylka_z_programu,
    )


#: Numer VAT UE bez prefiksu kraju wg XSD TNrVatUE: najwyżej 12 znaków, litery, cyfry, `+` i `*`.
#: Ta sama reguła pilnuje `CHECK` w `vat_ue_informacja_pozycja` (migracja 0167).
_NR_VAT_UE_XSD = re.compile(r"[0-9A-Z+*]{1,12}")


def nr_vat_ue_poprawny(nr: str) -> bool:
    return _NR_VAT_UE_XSD.fullmatch(nr) is not None


def zapisz_wnt(
    conn: sqlite3.Connection,
    *,
    dowod: str,
    nazwa_dostawcy: str,
    kraj_dostawcy: str,
    nr_vat_dostawcy: str,
    data_dostawy: date,
    data_wystawienia: date,
    waluta: str,
    kwota: Decimal,
    stawka_vat: str,
    prawo_do_odliczenia: rv.PrawoDoOdliczenia | None,
    proporcja: Decimal | None = None,
    kurs: Decimal | None = None,
    tabela_nbp: str | None = None,
    srodek_trwaly: bool | None = None,
    udzial_pojazdu: Decimal | None = None,
    potwierdzono_korekte_jpk: bool = False,
    data_zaplaty: date | None = None,
    wysylka_z_programu: bool = False,
) -> WynikNabycia:
    """WNT: nabycie towaru od dostawcy z innego państwa UE (art. 9 ust. 1 i art. 10
    ustawy o VAT). Obowiązek podatkowy: z chwilą wystawienia faktury, najpóźniej
    15. dnia miesiąca następującego po miesiącu dostawy (art. 20 ust. 5 ustawy o VAT).

    Dostawca musi mieć numer VAT UE z przedrostkiem kraju; bez niego nie ma WNT,
    więc odmowa (nie wybiera się za użytkownika, czy to podatnik)."""
    dostawca = klasyfikuj_dostawce(kraj_dostawcy, nr_vat_dostawcy)
    if not dostawca.z_ue:
        raise NieprawidloweDaneError(
            f"WNT wymaga dostawcy z państwa UE z numerem VAT UE, a kraj {dostawca.kraj} nie jest "
            "takim państwem. Dostawa z kraju spoza UE to import towarów (art. 33a), nie WNT.",
            kod="rejestr_vat.nabycie_wnt_kraj",
        )
    if not nr_vat_ue_poprawny(dostawca.nr_bez_kodu):
        raise NieprawidloweDaneError(
            f"Numer VAT UE dostawcy {nr_vat_dostawcy!r} ma {len(dostawca.nr_bez_kodu)} znaków bez prefiksu kraju. "
            "Informacja VAT-UE przyjmuje do 12 znaków: litery, cyfry, + i *. Przepisz numer z faktury bez "
            "nadmiarowych znaków.",
            kod="rejestr_vat.nabycie_wnt_nr",
        )
    return _zapisz(
        conn,
        rodzaj="WNT",
        kod_kraju_tin=dostawca.kod_kraju_tin,
        nr_kontrahenta=dostawca.nr_bez_kodu,
        nazwa_kontrahenta=nazwa_dostawcy,
        dowod=dowod,
        data_wystawienia=data_wystawienia,
        data_obowiazku=obowiazek_wdt(data_dostawy, data_wystawienia),
        waluta=waluta,
        kwota=kwota,
        stawka_vat=stawka_vat,
        kurs=kurs,
        tabela_nbp=tabela_nbp,
        prawo_do_odliczenia=prawo_do_odliczenia,
        proporcja=proporcja,
        srodek_trwaly=srodek_trwaly,
        udzial_pojazdu=udzial_pojazdu,
        potwierdzono_korekte_jpk=potwierdzono_korekte_jpk,
        data_zaplaty=data_zaplaty,
        wysylka_z_programu=wysylka_z_programu,
    )


def zapisz_import(
    conn: sqlite3.Connection,
    *,
    dowod: str,
    nazwa_dostawcy: str,
    data_dopuszczenia: date,
    kwota: Decimal,
    stawka_vat: str,
    prawo_do_odliczenia: rv.PrawoDoOdliczenia | None,
    proporcja: Decimal | None = None,
    srodek_trwaly: bool | None = None,
    udzial_pojazdu: Decimal | None = None,
    potwierdzono_korekte_jpk: bool = False,
    data_zaplaty: date | None = None,
    wysylka_z_programu: bool = False,
) -> WynikNabycia:
    """Import towarów rozliczany w deklaracji (art. 33a ust. 1 ustawy o VAT).

    `kwota` to podstawa opodatkowania w złotych z dokumentu celnego (wartość celna z cłem). Kursu nie ma:
    walutę przelicza się według przepisów celnych (art. 31a ust. 3), a nie po kursie średnim NBP.
    `dowod` to numer zgłoszenia celnego. Okres rozliczenia wynika z dnia
    dopuszczenia towaru, a ten dzień wpisuje użytkownik z dokumentu celnego."""
    return _zapisz(
        conn,
        rodzaj="IMP",
        kod_kraju_tin=None,
        nr_kontrahenta=NR_KONTRAHENTA_IMPORTU,
        nazwa_kontrahenta=nazwa_dostawcy,
        dowod=dowod,
        data_wystawienia=data_dopuszczenia,
        data_obowiazku=data_dopuszczenia,
        waluta="PLN",
        kwota=kwota,
        stawka_vat=stawka_vat,
        kurs=None,
        tabela_nbp=None,
        prawo_do_odliczenia=prawo_do_odliczenia,
        proporcja=proporcja,
        srodek_trwaly=srodek_trwaly,
        udzial_pojazdu=udzial_pojazdu,
        potwierdzono_korekte_jpk=potwierdzono_korekte_jpk,
        data_zaplaty=data_zaplaty,
        wysylka_z_programu=wysylka_z_programu,
    )


def rok_obowiazku(conn: sqlite3.Connection, nabycie_id: int) -> int:
    """Rok obowiązku podatkowego nabycia pierwotnego: rok, za który liczy się proporcja z art. 90. Korekta nie ma
    własnej proporcji, bo prawo do odliczenia dotyczy towaru z nabycia pierwotnego, więc rok bierze się z niego."""
    wiersz = conn.execute(
        "SELECT p.data_obowiazku FROM rejestr_vat_nabycie_towarow n "
        "JOIN rejestr_vat_nabycie_towarow p ON p.id = COALESCE(n.koryguje_id, n.id) WHERE n.id = ?",
        (nabycie_id,),
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Brak nabycia id={nabycie_id}.", kod="rejestr_vat.nabycie_brak")
    return date.fromisoformat(wiersz[0]).year


def sprawdz_aktywne(conn: sqlite3.Connection, *, nabycie_id: int) -> None:
    """Nabycie istnieje i nie jest wycofane. Wycofany wpis niesie tylko ślad, więc zmiana na nim odmawia prawdziwym
    powodem, zanim wywołujący zażąda czegokolwiek innego (np. wyboru środka trwałego)."""
    wiersz = conn.execute(
        "SELECT wycofane_dnia FROM rejestr_vat_nabycie_towarow WHERE id = ?", (nabycie_id,)
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Brak nabycia id={nabycie_id}.", kod="rejestr_vat.nabycie_brak")
    if wiersz[0] is not None:
        raise NieprawidloweDaneError(
            f"Nabycie id={nabycie_id} jest wycofane z {wiersz[0]}: prawo do odliczenia ustawia się na wpisie aktywnym.",
            kod="rejestr_vat.wycofane_juz",
        )


def ustaw_odliczenie(
    conn: sqlite3.Connection,
    *,
    nabycie_id: int,
    prawo_do_odliczenia: rv.PrawoDoOdliczenia | None,
    proporcja: Decimal | None,
    srodek_trwaly: bool | None = None,
    udzial_pojazdu: Decimal | None = None,
    data_zaplaty: date | None = None,
) -> tuple[str, ...]:
    """Wpisuje prawo do odliczenia nabyciu zapisanemu bez niego (wiersz sprzed wyboru przy zapisie)
    albo je zmienia. Podatek należny (K_24, K_26) i netto zostają bez zmian. `srodek_trwaly` None zostawia
    zapisany wybór; JPK wybiera wtedy K_40/K_41 albo K_42/K_43.

    Prawo obejmuje cały dokument: pozostałe stawki tej samej faktury i korekty tych wierszy dostają to samo
    prawo, bo korekta dziedziczy prawo nabycia, a VAT każdej korekty liczy się z jej własnego podatku (z minusem).
    Znacznik środka trwałego dotyczy towaru, więc dostaje go tylko wskazany wiersz z własnymi korektami: na jednej
    fakturze może być maszyna i materiały. Zwraca okresy zmienionych wierszy, rosnąco.

    Data zapłaty (przy metodzie kasowej) idzie na wszystkie pierwotne wiersze dokumentu; bez niej zostaje zapisana.
    Odmowa pada tylko przy zwiększeniu VAT do odliczenia: zmiana w dół nic nie odlicza przed zapłatą."""
    with transakcja(conn):
        sprawdz_aktywne(conn, nabycie_id=nabycie_id)
        # Reguła idzie za dokumentem pierwotnym: korekty dziedziczą prawo, więc jego dzień obowiązku i zapłata decydują.
        korzen = conn.execute(
            "SELECT p.data_obowiazku, p.rodzaj, p.data_zaplaty, p.prawo_do_odliczenia, p.proporcja_odliczenia "
            "FROM rejestr_vat_nabycie_towarow n "
            "JOIN rejestr_vat_nabycie_towarow p ON p.id = COALESCE(n.koryguje_id, n.id) WHERE n.id = ?",
            (nabycie_id,),
        ).fetchone()
        objete = _rodzina_nabycia(conn, nabycie_id)
        wiersze = conn.execute(
            "SELECT id, podatek_pln, koryguje_id, srodek_trwaly, prawo_do_odliczenia, proporcja_odliczenia, "
            "vat_do_odliczenia_pln, udzial_pojazdu, okres FROM rejestr_vat_nabycie_towarow "
            f"WHERE id IN ({', '.join('?' * len(objete))}) ORDER BY id",
            objete,
        ).fetchall()
        wiersz = next(w for w in wiersze if w[0] == nabycie_id)
        # Zmiana w dół przechodzi: odmowa tylko, gdy VAT do odliczenia rośnie. Oba liczy ta sama funkcja z podatku
        # pierwotnych wierszy (suma wartości bezwzględnych dokumentu), a brak prawa i `brak` to zero.
        podatek_dokumentu = sum((abs(Decimal(w[1])) for w in wiersze if w[2] is None), Decimal("0"))
        skuteczna_zaplata = data_zaplaty if data_zaplaty is not None else (
            None if korzen[2] is None else date.fromisoformat(korzen[2])
        )
        stara_proporcja = None if korzen[4] is None else Decimal(korzen[4])
        if _odliczenie_lub_zero(prawo_do_odliczenia, proporcja, podatek_dokumentu) > _odliczenie_lub_zero(
            korzen[3], stara_proporcja, podatek_dokumentu
        ):
            sprawdz_kasowy_zakup(
                conn,
                prawo=prawo_do_odliczenia,
                dzien_obowiazku=date.fromisoformat(korzen[0]),
                data_zaplaty=skuteczna_zaplata,
                pola_naleznego=_pola_naleznego(korzen[1]),
                opcja_daty=_opcja_daty_nabycia(korzen[1], zmiana=True),
                zmiana_prawa=True,
            )
        korzen_wiersza = wiersz[2] if wiersz[2] is not None else nabycie_id
        nowa_proporcja = str(proporcja) if proporcja is not None else None
        nowy_udzial = None if udzial_pojazdu is None else str(udzial_pojazdu)
        for w in wiersze:
            vat_abs = _vat_do_odliczenia(prawo_do_odliczenia, proporcja, abs(Decimal(w[1])))
            znak = -1 if w[2] is not None else 1
            nowy_vat = None if vat_abs is None else str(vat_abs * znak)
            ten_towar = korzen_wiersza in (w[0], w[2])
            nowy_srodek_wiersza = srodek_trwaly if ten_towar and srodek_trwaly is not None else (
                None if w[3] is None else bool(w[3])
            )
            conn.execute(
                "UPDATE rejestr_vat_nabycie_towarow "
                "SET prawo_do_odliczenia = ?, proporcja_odliczenia = ?, vat_do_odliczenia_pln = ?, srodek_trwaly = ?, "
                "udzial_pojazdu = ? WHERE id = ?",
                (
                    prawo_do_odliczenia,
                    nowa_proporcja,
                    nowy_vat,
                    _bool_na_kolumne(nowy_srodek_wiersza),
                    nowy_udzial,
                    w[0],
                ),
            )
        if data_zaplaty is not None:
            pierwotne = [w[0] for w in wiersze if w[2] is None]
            conn.execute(
                f"UPDATE rejestr_vat_nabycie_towarow SET data_zaplaty = ? WHERE id IN ({', '.join('?' * len(pierwotne))})",
                (data_zaplaty.isoformat(), *pierwotne),
            )
        przed_srodek = None if wiersz[3] is None else bool(wiersz[3])
        nowy_srodek = przed_srodek if srodek_trwaly is None else srodek_trwaly
        vat_do_odliczenia = _vat_do_odliczenia(prawo_do_odliczenia, proporcja, abs(Decimal(wiersz[1])))
        nowy_vat = str(vat_do_odliczenia * (-1 if wiersz[2] is not None else 1)) if vat_do_odliczenia is not None else None
        core_dziennik.zapisz(
            conn,
            operacja="rejestr_vat_nabycie_odliczenie",
            encja="rejestr_vat_nabycie_towarow",
            encja_id=nabycie_id,
            dane_przed={
                "prawo_do_odliczenia": wiersz[4],
                "proporcja_odliczenia": wiersz[5],
                "vat_do_odliczenia_pln": wiersz[6],
                "srodek_trwaly": przed_srodek,
                "udzial_pojazdu": wiersz[7],
                "data_zaplaty": korzen[2],
                "objete": [
                    {
                        "id": w[0],
                        "prawo_do_odliczenia": w[4],
                        "proporcja_odliczenia": w[5],
                        "vat_do_odliczenia_pln": w[6],
                        "srodek_trwaly": None if w[3] is None else bool(w[3]),
                        "udzial_pojazdu": w[7],
                    }
                    for w in wiersze
                ],
            },
            dane_po={
                "srodek_trwaly": nowy_srodek,
                "prawo_do_odliczenia": prawo_do_odliczenia,
                "proporcja_odliczenia": nowa_proporcja,
                "udzial_pojazdu": nowy_udzial,
                "vat_do_odliczenia_pln": nowy_vat,
                "data_zaplaty": skuteczna_zaplata.isoformat() if skuteczna_zaplata is not None else None,
                "objete_id": list(objete),
            },
        )
    return tuple(sorted({str(w[8]) for w in wiersze}))


def _rodzina_nabycia(conn: sqlite3.Connection, nabycie_id: int) -> list[int]:
    """Id nabycia, pozostałych stawek tego samego dokumentu i korekt tych wierszy, bez wycofanych. Korekta wskazuje
    nabycie pierwotne, więc dla korekty punktem wyjścia jest jej korzeń."""
    korzen = conn.execute(
        "SELECT COALESCE(koryguje_id, id) FROM rejestr_vat_nabycie_towarow WHERE id = ?", (nabycie_id,)
    ).fetchone()[0]
    dokument = conn.execute(
        "SELECT rodzaj, nr_kontrahenta, dowod FROM rejestr_vat_nabycie_towarow WHERE id = ?", (korzen,)
    ).fetchone()
    pierwotne = [
        w[0]
        for w in conn.execute(
            "SELECT id FROM rejestr_vat_nabycie_towarow WHERE koryguje_id IS NULL AND wycofane_dnia IS NULL "
            "AND rodzaj = ? AND nr_kontrahenta = ? AND dowod = ?",
            tuple(dokument),
        ).fetchall()
    ]
    if not pierwotne:
        return [nabycie_id]
    korekty = [
        w[0]
        for w in conn.execute(
            "SELECT id FROM rejestr_vat_nabycie_towarow WHERE wycofane_dnia IS NULL AND koryguje_id IN ("
            f"{', '.join('?' * len(pierwotne))})",
            pierwotne,
        ).fetchall()
    ]
    return sorted({nabycie_id, *pierwotne, *korekty})


def opis_nabycia_do_potwierdzenia(conn: sqlite3.Connection, *, nabycie_id: int) -> str:
    """Numer dokumentu, kontrahent i netto nabycia, które okno pyta o potwierdzenie przed skasowaniem. Tylko odczyt:
    bez blokad i bez zmiany stanu, bo o odmowie decyduje `usun_nabycie` (i wycofanie `wycofaj_nabycie`)."""
    wiersz = conn.execute(
        "SELECT dowod, nazwa_kontrahenta, nr_kontrahenta, netto_pln FROM rejestr_vat_nabycie_towarow WHERE id = ?",
        (nabycie_id,),
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Brak nabycia id={nabycie_id}.", kod="rejestr_vat.nabycie_brak")
    dowod, nazwa, nr, netto = wiersz
    return f"dokument {dowod}, kontrahent {nazwa} ({nr}), netto {_zaokr(Decimal(netto))} zł"


def opis_dowodu_do_potwierdzenia(conn: sqlite3.Connection, *, faktura_sprzedazy_id: int) -> str:
    """Numer faktury, nabywca, rodzaj i netto aktywnego dowodu wywozu, o które okno pyta przed wycofaniem.
    Netto to suma pozycji `0 WDT` albo `0 EX` tej faktury po korekcie, w walucie faktury (bez przeliczenia). Tylko odczyt."""
    wiersz = conn.execute(
        "SELECT f.numer, f.nabywca_nazwa, d.rodzaj, f.waluta FROM faktura_sprzedazy f "
        "JOIN dowod_wdt_eksportu d ON d.faktura_sprzedazy_id = f.id AND d.wycofane_dnia IS NULL "
        "WHERE f.id = ?",
        (faktura_sprzedazy_id,),
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(
            f"Faktura id={faktura_sprzedazy_id} nie ma aktywnego dowodu wywozu do wycofania.",
            kod="rejestr_vat.dowod_brak",
        )
    numer, nabywca, rodzaj, waluta = wiersz
    netto = sum(
        (Decimal(r[0]) for r in conn.execute(
            # Wiersz przed korektą (`stan_przed` = 1) to stan, który korekta zastąpiła, więc nie wchodzi do netto dowodu.
            "SELECT wartosc_netto FROM pozycja_faktury_sprzedazy WHERE faktura_id = ? AND stawka_vat = ? AND stan_przed = 0",
            (faktura_sprzedazy_id, _STAWKA_DOWODU[rodzaj]),
        ).fetchall()),
        Decimal("0"),
    )
    return f"dowód {rodzaj} faktury {numer}, nabywca {nabywca}, netto {_zaokr(netto)} {waluta}"


def usun_nabycie(conn: sqlite3.Connection, *, nabycie_id: int) -> str:
    """Usuwa nabycie (np. WNT z błędnym numerem albo pomyłkowy zapis), gdy nie ma ono korekt, i zostawia cały
    wiersz w dzienniku (`dane_przed`), żeby zniknięcie dało się ustalić i odtworzyć. Zwraca okres, za który
    nabycie było. Blokady wpisu wycofanego, złożonej informacji VAT-UE i JPK siedzą w `uslugi.towary_ue`."""
    with transakcja(conn):
        kursor = conn.execute("SELECT * FROM rejestr_vat_nabycie_towarow WHERE id = ?", (nabycie_id,))
        wiersz = kursor.fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(f"Brak nabycia id={nabycie_id}.", kod="rejestr_vat.nabycie_brak")
        dane = dict(zip([opis[0] for opis in kursor.description], wiersz))
        # Także korekta wycofana trzyma odwołanie do nabycia pierwotnego (klucz obcy), więc wtedy zostaje wycofanie.
        if conn.execute(
            "SELECT 1 FROM rejestr_vat_nabycie_towarow WHERE koryguje_id = ? LIMIT 1", (nabycie_id,)
        ).fetchone() is not None:
            raise NieprawidloweDaneError(
                f"Nabycie id={nabycie_id} ma korekty. Najpierw usuń korekty, potem nabycie; gdy któraś korekta "
                "jest wycofana, wycofaj też nabycie zamiast je usuwać.",
                kod="rejestr_vat.nabycie_korekty",
            )
        # Dane środka do korekty z proporcji należą do nabycia (klucz obcy), więc znikają razem z nim, a dziennik je trzyma.
        srodek = conn.execute(
            "SELECT rok_oddania, miesiac_oddania, nieruchomosc FROM rejestr_vat_srodek_nabycia WHERE nabycie_id = ?",
            (nabycie_id,),
        ).fetchone()
        if srodek is not None:
            dane["srodek_nabycia"] = dict(zip(("rok_oddania", "miesiac_oddania", "nieruchomosc"), srodek))
            conn.execute("DELETE FROM rejestr_vat_srodek_nabycia WHERE nabycie_id = ?", (nabycie_id,))
        core_dziennik.zapisz(
            conn,
            operacja="rejestr_vat_nabycie_usuniete",
            encja="rejestr_vat_nabycie_towarow",
            encja_id=nabycie_id,
            dane_przed=dane,
        )
        conn.execute("DELETE FROM rejestr_vat_nabycie_towarow WHERE id = ?", (nabycie_id,))
    return str(dane["okres"])


def _uzasadnienie_wycofania(tekst: str | None) -> str:
    opis = (tekst or "").strip()
    if not opis:
        raise NieprawidloweDaneError(
            "Podaj uzasadnienie wycofania (np. zła kwota, błędny numer dowodu). Wpis zostaje w rejestrze ze śladem.",
            kod="rejestr_vat.wycofanie_uzasadnienie",
        )
    return opis


def wycofaj_nabycie(conn: sqlite3.Connection, *, nabycie_id: int, uzasadnienie: str) -> str:
    """Wycofuje nabycie zapisane z błędem. Wiersz zostaje w bazie z datą i uzasadnieniem, ale przestaje wchodzić
    do rejestru, VAT-UE i JPK; numer dokumentu można wpisać ponownie. Ślad idzie do dziennika w tej samej
    transakcji. Zwraca okres, za który nabycie było. Nie sprawdza złożenia: to robi `uslugi.towary_ue`."""
    opis = _uzasadnienie_wycofania(uzasadnienie)
    with transakcja(conn):
        wiersz = conn.execute(
            "SELECT okres, rodzaj, nr_kontrahenta, dowod, netto_pln, podatek_pln, wycofane_dnia "
            "FROM rejestr_vat_nabycie_towarow WHERE id = ?",
            (nabycie_id,),
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(f"Brak nabycia id={nabycie_id}.", kod="rejestr_vat.nabycie_brak")
        if wiersz[6] is not None:
            raise NieprawidloweDaneError(
                f"Nabycie id={nabycie_id} jest już wycofane z {wiersz[6]}.", kod="rejestr_vat.wycofane_juz"
            )
        # Bez nabycia pierwotnego korekta z kwotami ujemnymi weszłaby do JPK sama.
        korekta = conn.execute(
            "SELECT id FROM rejestr_vat_nabycie_towarow WHERE koryguje_id = ? AND wycofane_dnia IS NULL LIMIT 1",
            (nabycie_id,),
        ).fetchone()
        if korekta is not None:
            raise NieprawidloweDaneError(
                f"Nabycie id={nabycie_id} ma korektę id={korekta[0]}. Najpierw wycofaj albo usuń korekty, "
                "potem nabycie.",
                kod="rejestr_vat.nabycie_korekty",
            )
        dzis = date.today().isoformat()
        conn.execute(
            "UPDATE rejestr_vat_nabycie_towarow SET wycofane_dnia = ?, wycofane_uzasadnienie = ? WHERE id = ?",
            (dzis, opis, nabycie_id),
        )
        core_dziennik.zapisz(
            conn,
            operacja="rejestr_vat_nabycie_wycofane",
            encja="rejestr_vat_nabycie_towarow",
            encja_id=nabycie_id,
            dane_przed={
                "okres": wiersz[0],
                "rodzaj": wiersz[1],
                "nr_kontrahenta": wiersz[2],
                "dowod": wiersz[3],
                "netto_pln": wiersz[4],
                "podatek_pln": wiersz[5],
                "wycofane_dnia": None,
            },
            dane_po={"wycofane_dnia": dzis, "uzasadnienie": opis},
        )
    return wiersz[0]


def wykazanie_dowodu(conn: sqlite3.Connection, *, faktura_sprzedazy_id: int) -> tuple[tuple[str, bool], ...]:
    """Wykazanie łańcucha dostawy z dowodem wywozu: pary (okres, czy 0 %) dla dowodu tego łańcucha i dla jego braku
    (dowód `None`, czyli powrót do stawki krajowej). Liczy się dla łańcucha, do którego należy faktura: wycofanie
    dowodu zmienia dowód całego łańcucha. Puste, gdy faktura nie jest w łańcuchu z K_21 albo K_22. Liczy się przed
    wycofaniem i po nim, żeby porównać, co się zmieniło."""
    for lancuch in _lancuchy(conn):
        if faktura_sprzedazy_id not in lancuch.czlonkowie:
            continue
        wykazanie: list[tuple[str, bool]] = []
        for ogniwo in lancuch.ogniwa:
            rodzaj = _rodzaj_wiersza(ogniwo)
            dowod = lancuch.dowody.get(rodzaj)
            if dowod is None:
                continue
            for wariant in (dowod, None):
                wykazanie.extend(_umiejscowienia(conn, lancuch, ogniwo, wariant))
        return tuple(dict.fromkeys(wykazanie))
    return ()


def faktura_z_dowodem_lancucha(conn: sqlite3.Connection, *, faktura_sprzedazy_id: int, rodzaj: str) -> int | None:
    """Id faktury z łańcucha tej dostawy, która ma aktywny dowód wywozu `rodzaj`, albo None."""
    for lancuch in _lancuchy(conn):
        if faktura_sprzedazy_id not in lancuch.czlonkowie:
            continue
        wiersz = conn.execute(
            "SELECT faktura_sprzedazy_id FROM dowod_wdt_eksportu WHERE wycofane_dnia IS NULL AND rodzaj = ? "
            f"AND faktura_sprzedazy_id IN ({', '.join('?' * len(lancuch.czlonkowie))}) ORDER BY data_otrzymania, id LIMIT 1",
            (rodzaj, *lancuch.czlonkowie),
        ).fetchone()
        return None if wiersz is None else int(wiersz[0])
    return None


def wycofaj_dowod(conn: sqlite3.Connection, *, faktura_sprzedazy_id: int, uzasadnienie: str) -> str:
    """Wycofuje aktywny dowód wywozu faktury. Dowód zostaje w bazie z datą i uzasadnieniem, a faktura wraca
    do stanu bez dowodu (stawka 0 % nie wejdzie do JPK ani VAT-UE, dopóki nie wpisze się nowego dowodu).
    Ślad idzie do dziennika w tej samej transakcji. Zwraca rodzaj wycofanego dowodu (WDT albo EKS)."""
    opis = _uzasadnienie_wycofania(uzasadnienie)
    with transakcja(conn):
        wiersz = conn.execute(
            "SELECT id, rodzaj, data_otrzymania, dokument FROM dowod_wdt_eksportu "
            "WHERE faktura_sprzedazy_id = ? AND wycofane_dnia IS NULL",
            (faktura_sprzedazy_id,),
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(
                f"Faktura id={faktura_sprzedazy_id} nie ma aktywnego dowodu wywozu do wycofania.",
                kod="rejestr_vat.dowod_brak",
            )
        dowod_id, rodzaj = wiersz[0], wiersz[1]
        dzis = date.today().isoformat()
        conn.execute(
            "UPDATE dowod_wdt_eksportu SET wycofane_dnia = ?, wycofane_uzasadnienie = ? WHERE id = ?",
            (dzis, opis, dowod_id),
        )
        core_dziennik.zapisz(
            conn,
            operacja="rejestr_vat_dowod_wycofany",
            encja="dowod_wdt_eksportu",
            encja_id=dowod_id,
            dane_przed={
                "faktura_sprzedazy_id": faktura_sprzedazy_id,
                "rodzaj": rodzaj,
                "data_otrzymania": wiersz[2],
                "dokument": wiersz[3],
                "wycofane_dnia": None,
            },
            dane_po={"wycofane_dnia": dzis, "uzasadnienie": opis},
        )
    return rodzaj


def okres_vat_ue(conn: sqlite3.Connection, nabycie_id: int) -> str:
    """Okres informacji VAT-UE, do którego należy nabycie: własny, a dla korekty okres nabycia pierwotnego."""
    okres = conn.execute(
        "SELECT COALESCE(p.okres, n.okres) FROM rejestr_vat_nabycie_towarow n "
        "LEFT JOIN rejestr_vat_nabycie_towarow p ON p.id = n.koryguje_id WHERE n.id = ?",
        (nabycie_id,),
    ).fetchone()[0]
    return str(okres)


def wiersze_okresu(conn: sqlite3.Connection, okres: str, *, dla_vat_ue: bool = False) -> tuple[WierszNabycia, ...]:
    """Nabycia z obowiązkiem w `okres` ('RRRR-MM'), w kolejności zapisu. Wycofane wpisy nie wchodzą.

    `dla_vat_ue=True` bierze korektę do okresu nabycia pierwotnego (`okres_vat_ue`), tak jak korektę WDT: w JPK idzie ona
    do okresu przyczyny, a w VAT-UE zmienia informację za okres nabycia (VAT-UEK).

    Wiersz bez prawa do odliczenia (sprzed migracji 0206) wraca z `prawo_do_odliczenia=None`:
    brak prawa blokuje JPK, nie VAT-UE, więc odmowę podejmuje `jpk.dane`."""
    wiersze = conn.execute(
        "SELECT n.id, n.okres, n.rodzaj, n.kod_kraju_tin, n.nr_kontrahenta, n.nazwa_kontrahenta, n.dowod, "
        "n.data_wystawienia, n.netto_pln, n.podatek_pln, n.prawo_do_odliczenia, n.vat_do_odliczenia_pln, n.srodek_trwaly "
        "FROM rejestr_vat_nabycie_towarow n LEFT JOIN rejestr_vat_nabycie_towarow p ON p.id = n.koryguje_id "
        f"WHERE {'COALESCE(p.okres, n.okres)' if dla_vat_ue else 'n.okres'} = ? AND n.wycofane_dnia IS NULL ORDER BY n.id",
        (okres,),
    ).fetchall()
    return tuple(
        WierszNabycia(
            id=w[0],
            okres=w[1],
            rodzaj=w[2],
            kod_kraju_tin=w[3],
            nr_kontrahenta=w[4],
            nazwa_kontrahenta=w[5],
            dowod=w[6],
            data_wystawienia=w[7],
            netto_pln=Decimal(w[8]),
            podatek_pln=Decimal(w[9]),
            prawo_do_odliczenia=w[10],
            vat_do_odliczenia_pln=Decimal(w[11]) if w[11] is not None else None,
            srodek_trwaly=None if w[12] is None else bool(w[12]),
        )
        for w in wiersze
    )


def zgrupuj_dokumenty(
    wiersze: tuple[WierszNabycia, ...], *, wedlug_srodka_trwalego: bool = False
) -> tuple[WierszNabycia, ...]:
    """Jeden wiersz na dokument dla JPK i sum: stawki tego samego dowodu (osobne wiersze z migracji 0341)
    lączą się w jeden wiersz z sumami kwot. Pierwszy wiersz grupy niesie kontrahenta i daty. Korekta ma
    swój dowód, więc zostaje osobnym wierszem z kwotami ujemnymi. `wedlug_srodka_trwalego` (ewidencja zakupu)
    nie łączy wierszy o różnym znaczniku środka trwałego, bo jedne idą do K_40/K_41, a drugie do K_42/K_43."""
    grupy: dict[tuple[str, str, str, bool | None], list[WierszNabycia]] = {}
    for w in wiersze:
        srodek = w.srodek_trwaly if wedlug_srodka_trwalego else None
        grupy.setdefault((w.rodzaj, w.nr_kontrahenta, w.dowod, srodek), []).append(w)
    wynik: list[WierszNabycia] = []
    for grupa in grupy.values():
        pierwszy = grupa[0]
        if len(grupa) == 1:
            wynik.append(pierwszy)
            continue
        # VAT grupy to suma VAT-u wszystkich jej wierszy, nie tylko pierwszego: wiersz bez prawa (None) może
        # otwierać grupę, a jego pozostali bracia z VAT-em nie mogą wtedy zniknąć z ewidencji.
        vaty = [w.vat_do_odliczenia_pln for w in grupa if w.vat_do_odliczenia_pln is not None]
        vat = sum(vaty, Decimal(0)) if vaty else None
        wynik.append(
            replace(
                pierwszy,
                netto_pln=sum((w.netto_pln for w in grupa), Decimal(0)),
                podatek_pln=sum((w.podatek_pln for w in grupa), Decimal(0)),
                vat_do_odliczenia_pln=vat,
            )
        )
    return tuple(wynik)


def _sprawdz_date_dowodu(data_otrzymania: date, dostawa: date) -> None:
    """Dowód wywozu nie przychodzi przed dostawą z faktury: wcześniejsza data to literówka albo zły
    dokument, więc program odmawia. Data z przyszłości sprawdza warstwa usługi (ma zegar)."""
    if data_otrzymania < dostawa:
        raise NieprawidloweDaneError(
            f"Dowód z {data_otrzymania:%d.%m.%Y} przyszedł przed dostawą z faktury ({dostawa:%d.%m.%Y}). "
            "Popraw datę otrzymania albo datę dostawy na fakturze.",
            kod="rejestr_vat.dowod_data",
        )


def zapisz_dowod(
    conn: sqlite3.Connection,
    *,
    faktura_sprzedazy_id: int,
    rodzaj: RodzajDowodu,
    data_otrzymania: date,
    dokument: str,
    dzisiaj: date | None = None,
) -> int:
    """Zapisuje dowód wywozu dla faktury z WDT (`rodzaj='WDT'`) albo eksportu
    (`rodzaj='EKS'`). Dowód dotyczy wyłącznie faktury z odpowiednią stawką 0 %."""
    opis = (dokument or "").strip()
    if not opis:
        raise NieprawidloweDaneError(
            "Podaj opis dowodu (np. numer CMR, MRN albo potwierdzenie wywozu).",
            kod="rejestr_vat.dowod_dane",
        )
    if rodzaj not in _STAWKA_DOWODU:
        raise NieprawidloweDaneError(f"Nieznany rodzaj dowodu {rodzaj!r}.", kod="rejestr_vat.dowod_dane")
    faktura = conn.execute(
        "SELECT data_wystawienia, data_sprzedazy FROM faktura_sprzedazy WHERE id = ?", (faktura_sprzedazy_id,)
    ).fetchone()
    if faktura is None:
        raise NieprawidloweDaneError(
            f"Brak faktury sprzedaży id={faktura_sprzedazy_id}.", kod="rejestr_vat.dowod_faktura"
        )
    _sprawdz_date_dowodu(data_otrzymania, date.fromisoformat(faktura[1] or faktura[0]))
    stawki = {
        w[0]
        for w in conn.execute(
            "SELECT stawka_vat FROM pozycja_faktury_sprzedazy WHERE faktura_id = ?",
            (faktura_sprzedazy_id,),
        ).fetchall()
    }
    if _STAWKA_DOWODU[rodzaj] not in stawki:
        raise NieprawidloweDaneError(
            f"Faktura id={faktura_sprzedazy_id} nie ma stawki {_STAWKA_DOWODU[rodzaj]}: dowód "
            f"{rodzaj} dotyczy tylko takiej dostawy.",
            kod="rejestr_vat.dowod_stawka",
        )
    # `dzisiaj` to dzień zapisu: w programie zawsze dziś, a testy scenariuszy z 2027 podają dzień otrzymania.
    dzis = dzisiaj if dzisiaj is not None else date.today()
    if data_otrzymania > dzis:
        raise NieprawidloweDaneError(
            f"Data otrzymania dowodu {data_otrzymania:%d.%m.%Y} jest z przyszłości (dziś {dzis:%d.%m.%Y}). "
            "Dowód wpisuje się w dniu, w którym przyszedł; literówkę w dacie trzeba poprawić.",
            kod="rejestr_vat.dowod_przyszla_data",
        )
    with transakcja(conn):
        try:
            cur = conn.execute(
                "INSERT INTO dowod_wdt_eksportu (faktura_sprzedazy_id, rodzaj, data_otrzymania, dokument) "
                "VALUES (?, ?, ?, ?)",
                (faktura_sprzedazy_id, rodzaj, data_otrzymania.isoformat(), opis),
            )
        except sqlite3.IntegrityError as blad:
            raise NieprawidloweDaneError(
                f"Faktura id={faktura_sprzedazy_id} ma już dowód wywozu. Drugi nie wchodzi.",
                kod="rejestr_vat.dowod_duplikat",
            ) from blad
        core_dziennik.zapisz(
            conn,
            operacja="rejestr_vat_dowod_zapisany",
            encja="dowod_wdt_eksportu",
            encja_id=cur.lastrowid,
            dane_po={
                "faktura_sprzedazy_id": faktura_sprzedazy_id,
                "rodzaj": rodzaj,
                "data_otrzymania": data_otrzymania.isoformat(),
                "dokument": opis,
            },
        )
    return cur.lastrowid or 0


def _data_obowiazku_korekty(
    obowiazek_nabycia: date,
    data_noty: date,
    przyczyna_od_wystawienia: bool | None,
    data_przyczyny: date | None,
) -> date:
    """Dzień, z którego miesiąc wyznacza okres korekty nabycia: dzień powstania przyczyny obniżenia podstawy
    (art. 30a ust. 1a ustawy o VAT). Ten sam okres wyznacza miejsce obniżenia VAT naliczonego (art. 86 ust. 19c).

    Program nie zgaduje, kiedy przyczyna powstała. `True` (przyczyna istniała od wystawienia nabycia, czyli pomyłka
    od początku) zostawia korektę w okresie nabycia. `False` wymaga dnia przyczyny, między obowiązkiem nabycia
    a datą noty. Brak odpowiedzi to odmowa."""
    if przyczyna_od_wystawienia is None:
        raise NieprawidloweDaneError(
            "Podaj, czy przyczyna obniżenia istniała od wystawienia nabycia: tak (pomyłka od początku, korekta idzie "
            "do okresu nabycia) albo nie (przyczyna powstała później, wtedy podaj jej datę). Program nie zgaduje okresu.",
            kod="rejestr_vat.nabycie_korekta_przyczyna",
        )
    if przyczyna_od_wystawienia:
        if data_przyczyny is not None:
            raise NieprawidloweDaneError(
                "Przy „tak” nie podaje się daty przyczyny: przyczyna istniała od nabycia, więc korekta idzie do "
                "jego okresu. Usuń datę albo zmień odpowiedź na „nie”.",
                kod="rejestr_vat.nabycie_korekta_przyczyna",
            )
        return obowiazek_nabycia
    if data_przyczyny is None:
        raise NieprawidloweDaneError(
            "Przy „nie” podaj datę, w której przyczyna powstała (RRRR-MM-DD): ona wyznacza okres korekty.",
            kod="rejestr_vat.nabycie_korekta_przyczyna",
        )
    if not obowiazek_nabycia <= data_przyczyny <= data_noty:
        raise NieprawidloweDaneError(
            f"Data przyczyny {data_przyczyny:%d.%m.%Y} musi być między obowiązkiem nabycia "
            f"({obowiazek_nabycia:%d.%m.%Y}) a datą noty ({data_noty:%d.%m.%Y}).",
            kod="rejestr_vat.nabycie_korekta_przyczyna",
        )
    return data_przyczyny


def zapisz_korekte(
    conn: sqlite3.Connection,
    *,
    nabycie_id: int,
    dowod: str,
    data_wystawienia: date,
    kwota: Decimal,
    przyczyna_od_wystawienia: bool | None = None,
    data_przyczyny: date | None = None,
    potwierdzono_korekte_jpk: bool = False,
    wysylka_z_programu: bool = False,
    dzisiaj: date | None = None,
) -> WynikNabycia:
    """Korekta nabycia (zmniejszenie podstawy, np. zwrot towaru): wiersz z kwotami ujemnymi tej samej
    stawki, kontrahenta i prawa do odliczenia co nabycie pierwotne. Kwota to wielkość zmniejszenia w walucie
    nabycia (dla PLN bez kursu).

    Okres korekty to okres powstania przyczyny (`_data_obowiazku_korekty`), nie data noty. Korekta w walucie obcej
    idzie po kursie i tabeli z nabycia pierwotnego (art. 31b ust. 1 ustawy o VAT): zmiana kursu nie zmienia
    podstawy. Limit liczy się w walucie nabycia; nota zamykająca kwotę do zera dostaje resztę złotych (netto i VAT).
    Nota nie może być wcześniejsza niż nabycie pierwotne ani z przyszłości; `dzisiaj` jak w `zapisz_dowod`."""
    dowod_n = (dowod or "").strip()
    if not dowod_n:
        raise NieprawidloweDaneError("Podaj numer dokumentu korekty (noty).", kod="rejestr_vat.nabycie_dane")
    with transakcja(conn):
        cur = conn.execute("SELECT * FROM rejestr_vat_nabycie_towarow WHERE id = ?", (nabycie_id,))
        wiersz = cur.fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(f"Brak nabycia id={nabycie_id}.", kod="rejestr_vat.nabycie_brak")
        pierwotne = dict(zip((k[0] for k in cur.description), wiersz))
        if pierwotne["koryguje_id"] is not None:
            raise NieprawidloweDaneError(
                f"Nabycie id={nabycie_id} jest korektą. Korektę wpisuje się do nabycia pierwotnego.",
                kod="rejestr_vat.nabycie_korekta",
            )
        dzis = dzisiaj if dzisiaj is not None else date.today()
        data_pierwotnego = date.fromisoformat(pierwotne["data_wystawienia"])
        if data_wystawienia < data_pierwotnego:
            raise NieprawidloweDaneError(
                f"Nota z {data_wystawienia:%d.%m.%Y} jest wcześniejsza niż nabycie {nabycie_id} "
                f"(wystawione {data_pierwotnego:%d.%m.%Y}): korekta nie może poprzedzać dokumentu, którego dotyczy.",
                kod="rejestr_vat.nabycie_korekta_data_noty",
            )
        if data_wystawienia > dzis:
            raise NieprawidloweDaneError(
                f"Nota z {data_wystawienia:%d.%m.%Y} jest z przyszłości (dziś {dzis:%d.%m.%Y}). "
                "Datę noty trzeba poprawić.",
                kod="rejestr_vat.nabycie_korekta_data_noty",
            )
        data_obowiazku_korekty = _data_obowiazku_korekty(
            date.fromisoformat(pierwotne["data_obowiazku"]),
            data_wystawienia,
            przyczyna_od_wystawienia,
            data_przyczyny,
        )
        if pierwotne["wycofane_dnia"] is not None:
            raise NieprawidloweDaneError(
                f"Nabycie id={nabycie_id} jest wycofane z {pierwotne['wycofane_dnia']}: korektę wpisuje się do "
                "wpisu aktywnego.",
                kod="rejestr_vat.wycofane_juz",
            )
        # Limit liczy się w walucie nabycia, bo nota zmniejsza kwotę dokumentu, a złote każdej noty zaokrąglają się osobno.
        # Nota zamykająca kwotę do zera bierze resztę złotych (netto i VAT), więc suma zgadza się co do grosza.
        korekty = conn.execute(
            "SELECT netto_pln, podatek_pln, kwota_waluty FROM rejestr_vat_nabycie_towarow "
            "WHERE koryguje_id = ? AND wycofane_dnia IS NULL",
            (nabycie_id,),
        ).fetchall()
        waluta = pierwotne["waluta"]
        zostalo_waluta = Decimal(pierwotne["kwota_waluty"]) + sum((Decimal(w[2]) for w in korekty), Decimal(0))
        zostalo_netto = Decimal(pierwotne["netto_pln"]) + sum((Decimal(w[0]) for w in korekty), Decimal(0))
        zostalo_podatek = Decimal(pierwotne["podatek_pln"]) + sum((Decimal(w[1]) for w in korekty), Decimal(0))
        if kwota > zostalo_waluta:
            raise NieprawidloweDaneError(
                f"Korekta przekracza kwotę nabycia {nabycie_id}: zostało {_zaokr(zostalo_waluta)} {waluta}. "
                "Wpisz kwotę do tej wysokości.",
                kod="rejestr_vat.nabycie_korekta_kwota",
            )
        kurs_pierwotny = None if pierwotne["kurs"] is None else Decimal(pierwotne["kurs"])
        netto_nowej = _netto_pln(kwota, waluta, kurs_pierwotny, pierwotne["tabela_nbp"])
        zamyka_korekte: tuple[Decimal, Decimal] | None = None
        if kwota == zostalo_waluta:
            zamyka_korekte = (zostalo_netto, zostalo_podatek)
        elif netto_nowej > zostalo_netto:
            raise NieprawidloweDaneError(
                f"Korekta {kwota} {waluta} po kursie to {netto_nowej} zł, a z podstawy zostało {zostalo_netto} zł. "
                f"Wpisz całe pozostałe {_zaokr(zostalo_waluta)} {waluta}, które zamyka nabycie.",
                kod="rejestr_vat.nabycie_korekta_kwota",
            )
        return _zapisz(
            conn,
            rodzaj=pierwotne["rodzaj"],
            kod_kraju_tin=pierwotne["kod_kraju_tin"],
            nr_kontrahenta=pierwotne["nr_kontrahenta"],
            nazwa_kontrahenta=pierwotne["nazwa_kontrahenta"],
            dowod=dowod_n,
            data_wystawienia=data_wystawienia,
            data_obowiazku=data_obowiazku_korekty,
            waluta=pierwotne["waluta"],
            kwota=kwota,
            stawka_vat=pierwotne["stawka_vat"],
            kurs=kurs_pierwotny,
            tabela_nbp=pierwotne["tabela_nbp"],
            prawo_do_odliczenia=pierwotne["prawo_do_odliczenia"],
            proporcja=(
                Decimal(pierwotne["proporcja_odliczenia"])
                if pierwotne["proporcja_odliczenia"] is not None
                else None
            ),
            koryguje_id=nabycie_id,
            srodek_trwaly=None if pierwotne["srodek_trwaly"] is None else bool(pierwotne["srodek_trwaly"]),
            udzial_pojazdu=pierwotne["udzial_pojazdu"],
            potwierdzono_korekte_jpk=potwierdzono_korekte_jpk,
            zamyka_korekte=zamyka_korekte,
            wysylka_z_programu=wysylka_z_programu,
        )


def termin_deklaracji(okres_konca: str) -> date:
    """Termin złożenia deklaracji VAT za okres kończący się w miesiącu `okres_konca`
    ('RRRR-MM'): 25. dnia następnego miesiąca, przesunięty na dzień roboczy."""
    rok, miesiac = int(okres_konca[:4]), int(okres_konca[5:7])
    rok_n, miesiac_n = (rok + 1, 1) if miesiac == 12 else (rok, miesiac + 1)
    dzien = int(rejestr_regul.wartosc(rejestr_regul.VAT_DZIEN_DEKLARACJI, date(rok_n, miesiac_n, 1)))
    return przesun_na_dzien_roboczy(date(rok_n, miesiac_n, dzien))


def _przesun_okres(okres: str, miesiecy: int) -> str:
    """'RRRR-MM' przesunięty o `miesiecy` miesięcy."""
    indeks = int(okres[:4]) * 12 + int(okres[5:7]) - 1 + miesiecy
    return f"{indeks // 12:04d}-{indeks % 12 + 1:02d}"


def _koniec_kwartalu(okres: str) -> str:
    return _przesun_okres(okres, (3 - int(okres[5:7]) % 3) % 3)


def _okres_pierwszy(okres: str, *, kwartalny: bool) -> str:
    """Okres deklaracji, w którym dostawa z dowodem wywozu może wypaść po raz pierwszy."""
    return _koniec_kwartalu(okres) if kwartalny else okres


@dataclass(frozen=True)
class Wykazanie:
    """Okres ewidencji, w którym dostawa z dowodem wywozu trafia do JPK i VAT-UE, i jej stawka."""

    okres: str
    #: True: stawka 0 %, bo dowód przyszedł przed terminem tego okresu. False: stawka krajowa.
    zerowa: bool
    #: True: 0 % wykazany korektą za okres powstania obowiązku, bo dowód przyszedł po jego terminie.
    korekta: bool = False


def _okres_nastepny(rodzaj: str, okres0: str, *, kwartalny: bool) -> str:
    """Okres, w którym dostawa idzie ze stawką krajową, gdy dowodu nie ma przed terminem:
    następny kwartał dla JPK_V7K, a dla miesięcznego WDT kolejny po następnym miesiącu (art. 42 ust. 12 pkt 2),
    dla eksportu następny miesiąc (art. 41 ust. 7)."""
    if kwartalny:
        return _przesun_okres(okres0, 3)
    return _przesun_okres(okres0, 2 if rodzaj == "WDT" else 1)


def wykazania(
    rodzaj: str, okres_obowiazku: str, *, kwartalny: bool, dowod: date | None
) -> tuple[Wykazanie, ...]:
    """Gdzie i z jaką stawką wykazać WDT (`rodzaj='WDT'`) albo eksport (`'EKS'`).

    Dowód przed terminem deklaracji za okres powstania obowiązku daje 0 % w tym okresie.
    WDT z dowodem po tym terminie wraca do okresu powstania obowiązku korektą (art. 42 ust. 12a
    ustawy o VAT) i w okresie następnym nie ma jej wcale: art. 42 ust. 12 pkt 1 i 2 stawkę krajową
    stosuje tylko wtedy, gdy dowodu nie ma przed terminem tego okresu, a dostawę już wykazano
    za okres powstania. Jeśli okres następny już ją wykazał ze stawką krajową, korekta jego
    deklaracji usuwa ją (`brakujace_wywozu` to wskazuje). Eksport bez dowodu idzie do okresu
    następnego (art. 41 ust. 7), dowód po terminie zostaje tam ze stawką krajową.
    Stawki krajowej program nie zna: podaje ją człowiek, a bez niej pozycja nie wchodzi do JPK.

    Termin dowodu liczy się od deklaracji za okres (przy kwartale od końca kwartału), ale WDT i eksport
    wykazują się w miesiącu powstania obowiązku, także przy kwartalnym rozliczeniu: ewidencja JPK ujmuje
    faktury i dokumenty wg daty powstania obowiązku (objaśnienia do JPK, cz. II pkt 13). Suma kwartału
    w deklaracji się nie zmienia.
    """
    okres0 = _okres_pierwszy(okres_obowiazku, kwartalny=kwartalny)
    if dowod is not None and dowod <= termin_deklaracji(okres0):
        return (Wykazanie(okres=okres_obowiazku, zerowa=True),)
    if rodzaj == "WDT" and dowod is not None:
        return (Wykazanie(okres=okres_obowiazku, zerowa=True, korekta=True),)
    okres_nastepny = _okres_nastepny(rodzaj, okres0, kwartalny=kwartalny)
    zerowa = dowod is not None and dowod <= termin_deklaracji(okres_nastepny)
    return (Wykazanie(okres=okres_nastepny, zerowa=zerowa),)


def okres_korekty(rodzaj: str, okres_obowiazku: str, *, kwartalny: bool, dowod: date) -> str:
    """Okres, w którym można wykazać 0 % korektą, gdy dowód przyszedł po terminie.

    WDT wraca do okresu powstania obowiązku (art. 42 ust. 12a ustawy o VAT), eksport do
    okresu otrzymania dowodu (art. 41 ust. 9).
    """
    if rodzaj == "WDT":
        return okres_obowiazku
    okres = dowod.isoformat()[:7]
    return _koniec_kwartalu(okres) if kwartalny else okres
#: Kolumny K stawki krajowej po stawce: (podstawa, podatek), jak w `SprzedazWiersz`.
_KOLUMNY_KRAJOWE: dict[str, tuple[str, str]] = {
    "23": ("k_19", "k_20"),
    "8": ("k_17", "k_18"),
    "5": ("k_15", "k_16"),
}

#: Wiersze rejestru z dostaw WDT albo eksportu (k_21 albo k_22), z dowodem wywozu. Stawki krajowe są na
#: pozycjach faktury (`_pozycje_wywozu`), nie na wierszu.
_SELECT_WYWOZU = """
SELECT w.*, f.nabywca_kod_kraju, f.nabywca_rodzaj_id, f.kurs_nbp AS kurs_faktury,
       f.nr_ksef AS nr_ksef_faktury, f.offline_przypadek,
       d.rodzaj AS rodzaj_dowodu, d.data_otrzymania
FROM rejestr_vat_sprzedaz w
LEFT JOIN faktura_sprzedazy f ON f.id = w.faktura_sprzedazy_id
LEFT JOIN dowod_wdt_eksportu d ON d.faktura_sprzedazy_id = w.faktura_sprzedazy_id AND d.wycofane_dnia IS NULL
"""

#: Aktywne dowody wywozu wszystkich faktur łańcuchów naraz. `_lancuchy` składa z nich najwcześniejszą datę każdego
#: rodzaju na łańcuch: korzeń i wszystkie jego korekty (typ 1 i 2, także korekty korekt). Dowód dotyczy towaru, nie
#: kwoty, więc jeden dowód na łańcuch wystarcza.
_SQL_DOWODY_LANCUCHA = """
SELECT faktura_sprzedazy_id, rodzaj, data_otrzymania FROM dowod_wdt_eksportu
WHERE wycofane_dnia IS NULL AND faktura_sprzedazy_id IN ({znaki})
"""


def okres_kwartalny(conn: sqlite3.Connection, okres: str) -> bool:
    """Czy za `okres` podatnik składa JPK_V7K (metoda z profilu, art. 99 ust. 2 i 3 ustawy o VAT)."""
    return podatki_profil.jpk_kwartalny(conn, okres, date.min) is True


def _metoda_okresu_wiersza(conn: sqlite3.Connection, okres: str) -> bool | None:
    """Metoda JPK za miesiąc obowiązku wiersza: `True` kwartalna, `False` miesięczna, `None`, gdy profil jej nie
    rozstrzyga (brak kartoteki na ten miesiąc albo dzień czynny bez częstotliwości). `okres_kwartalny` zamienia `None`
    na miesięczną, więc ustalanie pliku czyta metodę tutaj i odmawia przy `None`."""
    return podatki_profil.jpk_kwartalny(conn, okres, date.min)


def _zdanie_nieznanej_metody(dokument: str, rodzaj: str, okres_obowiazku: str, okres: str) -> str:
    return (
        f"Dokument {dokument} ({rodzaj}, obowiązek w {okres_obowiazku}) może wypaść w {okres}, a program nie zna "
        f"metody JPK za {okres_obowiazku}: brak wpisu częstotliwości JPK w kartotece VAT na ten miesiąc. "
        "Uzupełnij profil podatkowy albo kartotekę statusu VAT spółki (`vat-spolki popraw`), potem wygeneruj plik ponownie."
    )


def _zapytanie(conn: sqlite3.Connection, sql: str, parametry: tuple[object, ...] = ()) -> list[sqlite3.Row]:
    """Wiersze jako `sqlite3.Row`, bez zmiany `row_factory` połączenia wołającego."""
    kursor = conn.cursor()
    kursor.row_factory = sqlite3.Row
    return kursor.execute(sql, parametry).fetchall()


def _rodzaj_wiersza(w: sqlite3.Row) -> RodzajDowodu:
    return "WDT" if w["k_21"] is not None else "EKS"


#: Najwyższa dopuszczalna długość łańcucha `koryguje_fakture_id` (zabezpieczenie przed cyklem w danych).
_MAKS_GLEBOKOSC_LANCUCHA = 50


class _PozycjaRejestru(NamedTuple):
    """Pozycja faktury sprzedaży w kolejności `lp`. `stan_przed` = 1 dla wiersza przed korektą."""

    id: int
    lp: int
    nazwa: str
    ilosc: str
    jm: str
    cena_netto: str
    wartosc_netto: str
    stawka_vat: str
    stan_przed: int


@dataclass(frozen=True)
class _Lancuch:
    """Faktura pierwotna z korektami typu 1 i 2 (także korektami korekt): jeden łańcuch dostawy WDT albo eksportu.

    Okres i termin dowodu wywozu biorą się z korzenia. Każdy wiersz rejestru z K_21 albo K_22 w łańcuchu to osobne
    ogniwo i osobny wiersz JPK, z własnym numerem i datą. Dowód jest jeden na łańcuch: najwcześniejsza data aktywnego
    dowodu danego rodzaju w całym łańcuchu (dowód dotyczy towaru, nie kwoty)."""

    korzen: sqlite3.Row
    ogniwa: tuple[sqlite3.Row, ...]
    czlonkowie: tuple[int, ...]
    rodzice: dict[int, int]
    typy: dict[int, int | None]
    dowody: dict[str, date]

    @property
    def korzen_id(self) -> int:
        return int(self.korzen["faktura_sprzedazy_id"])

    @property
    def okres(self) -> str:
        return str(self.korzen["okres"])

    def rodzaje(self) -> tuple[str, ...]:
        return tuple(sorted({_rodzaj_wiersza(o) for o in self.ogniwa}))


def _korzen_faktury(rodzice: dict[int, int], fid: int) -> int:
    for _ in range(_MAKS_GLEBOKOSC_LANCUCHA):
        if fid not in rodzice:
            return fid
        fid = rodzice[fid]
    raise NieprawidloweDaneError(
        f"Łańcuch korekt od faktury id={fid} jest dłuższy niż {_MAKS_GLEBOKOSC_LANCUCHA} ogniw albo zapętlony.",
        kod="rejestr_vat.korekta_bez_korzenia",
    )


def _potomkowie(dzieci: dict[int, list[int]], korzen: int) -> tuple[int, ...]:
    """Korzeń i wszystkie faktury korygujące go bezpośrednio albo łańcuchem, korzeń pierwszy."""
    wynik = [korzen]
    stos = [korzen]
    while stos:
        for dziecko in dzieci.get(stos.pop(), []):
            wynik.append(dziecko)
            stos.append(dziecko)
    return (korzen, *sorted(wynik[1:]))


_SQL_LANCUCH_KOREKTY = (
    "SELECT id, koryguje_fakture_id, typ_korekty FROM faktura_sprzedazy WHERE koryguje_fakture_id IS NOT NULL "
    "AND (status IS NULL OR status <> 'odrzucona')"
)


def _lancuchy(conn: sqlite3.Connection) -> tuple[_Lancuch, ...]:
    """Łańcuchy WDT i eksportu z wierszami K_21 albo K_22, od korzenia w kolejności id.

    Faktura odrzucona przez KSeF nie jest w obrocie, więc nie jest ogniwem (tak samo pomija ją zwykły odczyt JPK).
    Bez okna czasowego: korekta TypKorekty 2 wraca do miesiąca swojego wystawienia, a korzeń może leżeć dowolnie
    wcześnie. Łańcuch bez wiersza korzenia w rejestrze to odmowa, bo nie wiadomo, za który okres go ująć."""
    rodzice: dict[int, int] = {}
    typy_wszystkie: dict[int, int | None] = {}
    dzieci: dict[int, list[int]] = {}
    for fid, kor, typ in _zapytanie_krotki(conn, _SQL_LANCUCH_KOREKTY):
        rodzice[fid] = kor
        typy_wszystkie[fid] = typ
        dzieci.setdefault(kor, []).append(fid)
    kandydaci = [
        int(r[0])
        for r in _zapytanie_krotki(
            conn,
            "SELECT faktura_sprzedazy_id FROM rejestr_vat_sprzedaz "
            "WHERE (k_21 IS NOT NULL OR k_22 IS NOT NULL) AND faktura_sprzedazy_id NOT IN "
            "(SELECT id FROM faktura_sprzedazy WHERE status = 'odrzucona') ORDER BY faktura_sprzedazy_id",
        )
    ]
    korzenie = sorted({_korzen_faktury(rodzice, fid) for fid in kandydaci})
    czlonkowie_lancuchow = [(korzen_id, _potomkowie(dzieci, korzen_id)) for korzen_id in korzenie]
    # Jedno zapytanie o wiersze i jedno o dowody dla wszystkich faktur wszystkich łańcuchów: liczba zapytań nie rośnie
    # z liczbą łańcuchów. Łańcuchy składa się w pamięci.
    wszyscy = sorted({fid for _, czlonkowie in czlonkowie_lancuchow for fid in czlonkowie})
    if not wszyscy:
        return ()
    znaki = ", ".join("?" for _ in wszyscy)
    wiersze_faktury: dict[int, list[sqlite3.Row]] = {}
    for r in _zapytanie(conn, _SELECT_WYWOZU + f" WHERE w.faktura_sprzedazy_id IN ({znaki})", tuple(wszyscy)):
        wiersze_faktury.setdefault(int(r["faktura_sprzedazy_id"]), []).append(r)
    dowody_faktury: dict[int, list[tuple[str, date]]] = {}
    for fid, rodzaj, data in _zapytanie_krotki(conn, _SQL_DOWODY_LANCUCHA.format(znaki=znaki), tuple(wszyscy)):
        dowody_faktury.setdefault(int(fid), []).append((str(rodzaj), date.fromisoformat(str(data))))
    wynik: list[_Lancuch] = []
    for korzen_id, czlonkowie in czlonkowie_lancuchow:
        ogniwa = tuple(
            r
            for fid in czlonkowie
            for r in wiersze_faktury.get(fid, ())
            if r["k_21"] is not None or r["k_22"] is not None
        )
        if not ogniwa:
            continue
        korzen_wiersze = wiersze_faktury.get(korzen_id, [])
        if not korzen_wiersze:
            raise NieprawidloweDaneError(
                f"Korekta wskazuje fakturę id={korzen_id}, która nie ma wiersza w rejestrze VAT: nie wiadomo, za który "
                "okres ująć dostawę WDT albo eksportu.",
                kod="rejestr_vat.korekta_bez_korzenia",
            )
        dowody: dict[str, date] = {}
        for fid in czlonkowie:
            for rodzaj, data in dowody_faktury.get(fid, ()):
                if rodzaj not in dowody or data < dowody[rodzaj]:
                    dowody[rodzaj] = data
        wynik.append(
            _Lancuch(
                korzen=korzen_wiersze[0],
                ogniwa=ogniwa,
                czlonkowie=czlonkowie,
                rodzice={fid: rodzice[fid] for fid in czlonkowie if fid in rodzice},
                typy={fid: typy_wszystkie.get(fid) for fid in czlonkowie},
                dowody=dowody,
            )
        )
    return tuple(wynik)


def _zapytanie_krotki(conn: sqlite3.Connection, sql: str, parametry: tuple[object, ...] = ()) -> list[tuple]:
    """Krotki wyników bez zmiany `row_factory` połączenia wołającego."""
    kursor = conn.cursor()
    kursor.row_factory = None
    return [tuple(r) for r in kursor.execute(sql, parametry).fetchall()]


def _pozycje_faktury(conn: sqlite3.Connection, fid: int) -> list[_PozycjaRejestru]:
    return [
        _PozycjaRejestru(*r)
        for r in _zapytanie_krotki(
            conn,
            "SELECT id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto, stawka_vat, stan_przed "
            "FROM pozycja_faktury_sprzedazy WHERE faktura_id = ? ORDER BY lp",
            (fid,),
        )
    ]


def _pary_korekty(pozycje: list[_PozycjaRejestru]) -> list[tuple[_PozycjaRejestru, _PozycjaRejestru]] | None:
    """Pary (przed, po) korekty w kolejności lp; None, gdy wiersze nie tworzą par."""
    if len(pozycje) % 2:
        return None
    pary = list(zip(pozycje[0::2], pozycje[1::2], strict=True))
    if any(not przed.stan_przed or po.stan_przed for przed, po in pary):
        return None
    return pary


def _klucz_pozycji(p: _PozycjaRejestru) -> tuple[str, Decimal, str, Decimal, Decimal, str]:
    """Treść pozycji, po której wiersz `przed` korekty poznaje swój oryginał. Korekta kopiuje pozycję bez zmian."""
    return (p.nazwa, Decimal(p.ilosc), p.jm, Decimal(p.cena_netto), Decimal(p.wartosc_netto), p.stawka_vat)


def _pozycja_korzenia(
    conn: sqlite3.Connection,
    lancuch: _Lancuch,
    fid: int,
    klucz: tuple[str, Decimal, str, Decimal, Decimal, str],
    rodzaj: str,
) -> int | None:
    """Id pozycji faktury pierwotnej, której stan zgadza się z `klucz` (stan przed korektą `fid`), albo None.

    Pary korekty numeruje się w kolejności lp, nie według pozycji korzenia (`faktury/wystaw.py`), więc dopasowanie
    idzie po treści. Korekta zawiera pary tylko dla zmienionych pozycji: niezmieniona zostaje w rodzicu, więc szukanie
    idzie w górę łańcucha, aż do korzenia. Z kilku pozycji o tej samej treści bierze się dowolną, gdy mają tę samą stawkę
    krajową: wynik jest ten sam. Przy różnych stawkach nie wiadomo, którą zmienia korekta."""
    while True:
        if fid == lancuch.korzen_id:
            pasujace = [p.id for p in _pozycje_faktury(conn, fid) if _klucz_pozycji(p) == klucz]
            stawki = {_stawka_pozycji_korzenia(conn, poz_id, rodzaj) for poz_id in pasujace}
            return pasujace[0] if len(stawki) == 1 else None
        pary = _pary_korekty(_pozycje_faktury(conn, fid))
        if pary is None:
            return None
        zgodne = [przed for przed, po in pary if _klucz_pozycji(po) == klucz]
        if len({_klucz_pozycji(p) for p in zgodne}) > 1:
            return None
        if zgodne:
            klucz = _klucz_pozycji(zgodne[0])
        fid = lancuch.rodzice[fid]


def _stawka_pozycji_korzenia(
    conn: sqlite3.Connection, poz_id: int, rodzaj: str
) -> tuple[str | None, bool, bool]:
    """Stawka krajowa pozycji korzenia: (stawka, cena brutto, do potwierdzenia). Stawka towaru to jego stawka VAT
    (23, 8, 5), a dla pozycji `0 WDT` albo `0 EX` stawka wpisana przez człowieka (`stawka_krajowa_pozycji`)."""
    stawka_vat = conn.execute("SELECT stawka_vat FROM pozycja_faktury_sprzedazy WHERE id = ?", (poz_id,)).fetchone()[0]
    if stawka_vat in _KOLUMNY_KRAJOWE:
        return stawka_vat, False, False
    if stawka_vat != _STAWKA_DOWODU[rodzaj]:
        return None, False, False
    wiersz = conn.execute(
        "SELECT stawka_vat, cena_brutto, do_potwierdzenia FROM stawka_krajowa_pozycji WHERE pozycja_faktury_id = ?",
        (poz_id,),
    ).fetchone()
    if wiersz is None:
        return None, False, False
    return str(wiersz[0]), bool(wiersz[1]), bool(wiersz[2])


def _naprawa_id(conn: sqlite3.Connection, lancuch: _Lancuch, rodzaj: str) -> int:
    """Faktura, na której wpisuje się brakujący dowód: najnowsza z łańcucha, która niesie stawkę 0 % tego rodzaju.
    Dowód wpisuje się tylko na fakturę z taką pozycją (`zapisz_dowod`), a korzeń dostawy krajowej jej nie ma."""
    z_zerem = [
        fid
        for fid in lancuch.czlonkowie
        if any(o["faktura_sprzedazy_id"] == fid and _rodzaj_wiersza(o) == rodzaj for o in lancuch.ogniwa)
        and conn.execute(
            "SELECT 1 FROM pozycja_faktury_sprzedazy WHERE faktura_id = ? AND stawka_vat = ?",
            (fid, _STAWKA_DOWODU[rodzaj]),
        ).fetchone()
    ]
    return max(z_zerem) if z_zerem else lancuch.korzen_id


#: Kolumny K zwykłej sprzedaży, które może nieść wiersz dostawy albo eksportu tej samej faktury
#: (np. usługa 23 % na fakturze z eksportem). Należą do miesiąca powstania obowiązku.
_KOLUMNY_ZWYKLEJ_SPRZEDAZY = ("k_10", "k_11", "k_12", "k_13", "k_15", "k_16", "k_17", "k_18", "k_19", "k_20")


def _zwykla_sprzedaz(w: sqlite3.Row) -> dict[str, Decimal]:
    return {k: Decimal(w[k]) for k in _KOLUMNY_ZWYKLEJ_SPRZEDAZY if w[k] is not None}


def _scal(*czesci: dict[str, Decimal]) -> dict[str, Decimal]:
    """Sumuje kwoty K jednego wiersza, gdy zwykła sprzedaż i wywóz trafiają do tej samej kolumny."""
    wynik: dict[str, Decimal] = {}
    for czesc in czesci:
        for klucz, kwota in czesc.items():
            wynik[klucz] = wynik.get(klucz, Decimal("0")) + kwota
    return wynik


def wywoz_do_okresu(
    conn: sqlite3.Connection, okres: str, *, dla_jpk: bool = True
) -> tuple[tuple[tuple[sqlite3.Row, dict[str, Decimal]], ...], tuple[str, ...]]:
    """Dostawy WDT i eksportu wykazane w `okres`, z kwotami K do ewidencji, oraz odmowy pozycji.

    Metoda rozliczania (miesięczna albo kwartalna) bierze się z okresu powstania obowiązku danego wiersza, a nie
    z `okres` pliku: po zmianie metody dostawa wypada w jednym okresie, wynikającym z metody, na którą przypadł
    jej obowiązek, i nie znika ani nie wchodzi dwa razy.

    Dostawa, której pozycja wypada ze stawką krajową bez wpisanej albo potwierdzonej stawki, nie wchodzi do JPK.
    Odmowa dotyczy całej dostawy (faktury), a komunikat podaje pozycje do uzupełnienia. `dla_jpk=False` daje zdania
    dla VAT-UE: bez słowa o JPK, raz na łańcuch i tylko dla WDT, bo eksport nie wchodzi do VAT-UE (art. 100 ust. 1
    ustawy o VAT).

    Wiersz faktury z dostawą albo eksportem może nieść też zwykłą sprzedaż (kolumny K z
    `_KOLUMNY_ZWYKLEJ_SPRZEDAZY`). Ta część należy do okresu powstania obowiązku, a JPK czyta ten
    wiersz tylko przez tę funkcję, bo zwykłe odczytanie pomija wiersze z k_21 albo k_22. Gdy oba
    wypadają w `okres`, idą jednym wierszem ewidencji; gdy część wywozowa idzie gdzie indziej,
    zwykła sprzedaż zostaje w miesiącu powstania obowiązku osobno.

    Każde ogniwo łańcucha z K_21 albo K_22 (korzeń i każda korekta typu 1 albo 2) daje osobny wiersz z własnym numerem
    i datą, dokładnie raz. Okres i stawkę 0 % ustala `_umiejscowienia` z korzenia (dla typu 2 z miesiąca wystawienia korekty).
    Kwota ogniwa z korekty to różnica (para przed i po): przy 0 % wchodzi w całości, a przy stawce krajowej dzieli się
    na stawki towaru z pozycji korzenia (`_krajowe_ogniwa`), więc VAT liczy się od właściwej stawki.
    """
    wiersze: list[tuple[sqlite3.Row, dict[str, Decimal]]] = []
    odmowy: list[str] = []
    for lancuch in _lancuchy(conn):
        for ogniwo in lancuch.ogniwa:
            rodzaj = _rodzaj_wiersza(ogniwo)
            kolumna = "k_21" if rodzaj == "WDT" else "k_22"
            czesci: list[dict[str, Decimal]] = []
            # Wiersz kasowy (kasowa = 1) należy do vat_kasowy, tak jak w zwykłym odczycie JPK.
            if ogniwo["okres"] == okres and ogniwo["kasowa"] == 0:
                czesci.append(_zwykla_sprzedaz(ogniwo))
            dowod = lancuch.dowody.get(rodzaj)
            metoda = _metoda_okresu_wiersza(conn, lancuch.okres)
            umiejscowienia: tuple[tuple[str, bool], ...] = ()
            if metoda is None:
                # Metody nie znamy, a ogniwo może wypaść w `okres` przy jednej z dwóch. Plik odmawia wtedy z numerem
                # dokumentu. Zwykła sprzedaż ogniwa (wyżej) zależy tylko od jego okresu, więc zostaje.
                if any(
                    mozliwy == okres
                    for kwartalna in (False, True)
                    for mozliwy, _ in _umiejscowienia(conn, lancuch, ogniwo, dowod, kwartalny=kwartalna)
                ):
                    odmowy.append(_zdanie_nieznanej_metody(ogniwo["dowod_sprzedazy"], rodzaj, lancuch.okres, okres))
            else:
                umiejscowienia = _umiejscowienia(conn, lancuch, ogniwo, dowod, kwartalny=metoda)
            for wykazany_okres, zerowa in umiejscowienia:
                if wykazany_okres != okres:
                    continue
                kwota = Decimal(ogniwo[kolumna])
                if zerowa:
                    czesci.append({kolumna: kwota})
                    continue
                kwoty, odmowa = _krajowe_ogniwa(conn, lancuch, ogniwo, okres)
                if odmowa is not None:
                    if dla_jpk:
                        odmowy.append(odmowa)
                    elif rodzaj == "WDT":
                        uwaga = _uwaga_stawki_vat_ue(conn, lancuch, okres)
                        if uwaga is not None and uwaga not in odmowy:
                            odmowy.append(uwaga)
                    continue
                czesci.append(kwoty)
            wynik = _scal(*czesci)
            if wynik:
                wiersze.append((ogniwo, wynik))
    return tuple(wiersze), tuple(odmowy)


def _uwaga_stawki_vat_ue(conn: sqlite3.Connection, lancuch: _Lancuch, okres: str) -> str | None:
    """Zdanie dla VAT-UE o WDT, które za `okres` wypada ze stawką krajową, a stawka towaru z pozycji korzenia nie jest
    wpisana albo potwierdzona. `None`, gdy stawki są: podział korekty na stawki dotyczy tylko JPK."""
    numer = str(lancuch.korzen["dowod_sprzedazy"])
    pozycje = _pozycje_wywozu(conn, lancuch.korzen_id, "WDT")
    bez_stawki = [poz for poz in pozycje if poz.stawka_krajowa is None]
    if bez_stawki:
        komenda = _KOMENDA_STAWKI.format(faktura=lancuch.korzen_id)
        return f"{_zdanie_brak_stawki_vat_ue(numer, 'WDT', okres, bez_stawki)} Wpisz: {komenda}."
    do_potwierdzenia = [poz for poz in pozycje if poz.do_potwierdzenia]
    if do_potwierdzenia:
        return _zdanie_potwierdzenia_vat_ue(numer, "WDT", okres, do_potwierdzenia)
    return None


def czlonkowie_wywozu_zerowe(conn: sqlite3.Connection) -> frozenset[int]:
    """Faktury łańcuchów WDT i eksportu, których wiersz wykazuje się ze stawką 0 % (w jakimkolwiek okresie).

    VAT-UE bierze pozycje z okresu transakcji pierwotnej (korekta do tego okresu, nie do miesiąca wystawienia), więc
    o wejściu do informacji decyduje ta lista, a okres ustala wołający z korzenia. JPK pyta o okres przez `wywoz_do_okresu`."""
    wynik: set[int] = set()
    for lancuch in _lancuchy(conn):
        for ogniwo in lancuch.ogniwa:
            rodzaj = _rodzaj_wiersza(ogniwo)
            if any(zerowa for _okres, zerowa in _umiejscowienia(conn, lancuch, ogniwo, lancuch.dowody.get(rodzaj))):
                wynik.add(int(ogniwo["faktura_sprzedazy_id"]))
    return frozenset(wynik)


def _umiejscowienia(
    conn: sqlite3.Connection,
    lancuch: _Lancuch,
    ogniwo: sqlite3.Row,
    dowod: date | None,
    *,
    kwartalny: bool | None = None,
) -> tuple[tuple[str, bool], ...]:
    """Okres, w którym ogniwo wchodzi do JPK, i czy ze stawką 0 % (True) czy krajową (False), przy dowodzie `dowod`
    tego rodzaju (najwcześniejszym w łańcuchu albo None).

    Korzeń i korekta typu 1 wykazują się wg `wykazania` z okresu korzenia (typ 1 ma okres korzenia). Korekta typu 2
    zmienia podstawę tej samej dostawy, więc ma jej stawkę: gdy korzeń wychodzi z 0 %, także po dowodzie otrzymanym po
    terminie (art. 42 ust. 12a ustawy o VAT), korekta też ma 0 %, w późniejszym z okresów: miesiąc jej wystawienia `M`
    i okres wykazania korzenia. Bez 0 % korzenia idzie ze stawką krajową w późniejszym z okresów `M` i okresu, w którym
    korzeń wykazuje się bez dowodu (art. 29a ust. 17 ustawy o VAT; wykładnia, do potwierdzenia przez księgowego)."""
    rodzaj = _rodzaj_wiersza(ogniwo)
    okres_korzenia = lancuch.okres
    # Wołający, który sam rozstrzygnął metodę (albo próbuje obu), podaje ją; inaczej czyta ją profil.
    if kwartalny is None:
        kwartalny = okres_kwartalny(conn, okres_korzenia)
    wykazanie = wykazania(rodzaj, okres_korzenia, kwartalny=kwartalny, dowod=dowod)
    if lancuch.typy.get(int(ogniwo["faktura_sprzedazy_id"])) != 2:
        return tuple((w.okres, w.zerowa) for w in wykazanie)
    miesiac = str(ogniwo["okres"])
    zerowe = [w.okres for w in wykazanie if w.zerowa]
    if zerowe:
        return ((max(miesiac, zerowe[0]), True),)
    nastepny = wykazania(rodzaj, okres_korzenia, kwartalny=kwartalny, dowod=None)[0].okres
    return ((max(miesiac, nastepny), False),)


def _krajowe_ogniwa(
    conn: sqlite3.Connection, lancuch: _Lancuch, ogniwo: sqlite3.Row, okres: str
) -> tuple[dict[str, Decimal], str | None]:
    """Kwoty K krajowe (podstawa i VAT po stawkach towaru) ogniwa wykazywanego ze stawką krajową w `okres`, albo
    odmowa z komunikatem. Stawki towaru czytane są z pozycji korzenia; program ich nie zgaduje."""
    rodzaj = _rodzaj_wiersza(ogniwo)
    kolumna = "k_21" if rodzaj == "WDT" else "k_22"
    kwota = Decimal(ogniwo[kolumna])
    numer_korzenia = str(lancuch.korzen["dowod_sprzedazy"])
    numer = str(ogniwo["dowod_sprzedazy"])
    fid = int(ogniwo["faktura_sprzedazy_id"])
    pozycje_korzenia = _pozycje_wywozu(conn, lancuch.korzen_id, rodzaj)
    bez_stawki = [poz for poz in pozycje_korzenia if poz.stawka_krajowa is None]
    do_potwierdzenia = [poz for poz in pozycje_korzenia if poz.do_potwierdzenia]
    if bez_stawki or do_potwierdzenia:
        return {}, (
            f"{_zdanie_stawki(numer_korzenia, rodzaj, okres, bez_stawki, do_potwierdzenia)} "
            f"Wpisz: {_wskazowka_stawek(lancuch.korzen_id, pozycje_korzenia)}."
        )
    wagi: dict[tuple[str, bool], Decimal] = {}
    if fid == lancuch.korzen_id:
        if kwota == 0:
            return {}, None
        for poz in pozycje_korzenia:
            assert poz.stawka_krajowa is not None  # brak stawki odrzucono wyzej
            klucz = (poz.stawka_krajowa, poz.cena_brutto)
            wagi[klucz] = wagi.get(klucz, Decimal(0)) + poz.netto
    else:
        pary = _pary_korekty(_pozycje_faktury(conn, fid))
        if pary is None:
            return {}, (
                f"Korekta {numer} (id={fid}) nie ma pary przed i po korektą dla każdej zmienionej pozycji, więc nie da "
                f"się rozdzielić kwoty {kwota} na stawki faktury {numer_korzenia}. Nie wchodzi do JPK za {okres}."
            )
        zero = _STAWKA_DOWODU[rodzaj]
        for przed, po in pary:
            roznica = (
                Decimal(po.wartosc_netto) if po.stawka_vat == zero else Decimal(0)
            ) - (Decimal(przed.wartosc_netto) if przed.stawka_vat == zero else Decimal(0))
            if roznica == 0:
                continue
            poz_id = _pozycja_korzenia(conn, lancuch, lancuch.rodzice[fid], _klucz_pozycji(przed), rodzaj)
            if poz_id is None:
                return {}, (
                    f"Korekta {numer} (id={fid}) zmienia pozycję {przed.nazwa!r}, której nie da się dopasować do "
                    f"pozycji faktury {numer_korzenia}: nie wiadomo, jaką stawkę krajową jej przypisać. Nie wchodzi do JPK "
                    f"za {okres}."
                )
            stawka, brutto, potwierdzic = _stawka_pozycji_korzenia(conn, poz_id, rodzaj)
            if stawka is None or potwierdzic:
                return {}, (
                    f"Pozycja {przed.nazwa!r} faktury {numer_korzenia} nie ma potwierdzonej stawki krajowej, a korekta {numer} "
                    f"zmienia jej kwotę. Wpisz: {_KOMENDA_STAWKI.format(faktura=lancuch.korzen_id)}."
                )
            klucz = (stawka, brutto)
            wagi[klucz] = wagi.get(klucz, Decimal(0)) + roznica
    kurs = Decimal(ogniwo["kurs_faktury"]) if ogniwo["kurs_faktury"] is not None else Decimal(1)
    kwoty = _podziel_kwote(wagi, kwota, kurs)
    if kwoty is None:
        return {}, (
            f"Korekta {numer} (id={fid}) ma kwotę {kwota} do wykazania ze stawką krajową, a jej zmiany pozycji nie "
            f"dadzą się rozdzielić na stawki. Nie wchodzi do JPK za {okres}."
        )
    return kwoty, None


@dataclass(frozen=True)
class _PozycjaWywozu:
    id: int
    nazwa: str
    #: Wartość netto w walucie faktury, tak jak na pozycji.
    netto: Decimal
    waluta: str
    #: Stawka krajowa wpisana na pozycji, albo None, gdy jeszcze nie wpisano.
    stawka_krajowa: str | None
    #: Cena pozycji jest brutto (zawiera podatek krajowy), a nie netto. Art. 29a ust. 1 i 6 pkt 1 ustawy o VAT.
    cena_brutto: bool
    #: Stawka wpisana bez pytania o cenę netto albo brutto (migracja 0341 oznacza takie wiersze), jeszcze niepotwierdzona.
    do_potwierdzenia: bool


#: Komenda, którą program podaje przy braku stawki krajowej; `{faktura}` to id faktury sprzedaży.
#: `--cena` jest wymagane przy każdym zapisie. Jedna stawka na całą fakturę to `--stawka`, różne stawki to
#: `--pozycja ID=STAWKA` dla każdej pozycji (`--stawka` i `--pozycja` się wykluczają, a brak pozycji odmawia).
_KOMENDA_STAWKI = (
    "rejestr-vat stawka-krajowa --faktura {faktura} --cena netto|brutto "
    "(--stawka 23|8|5 dla całej faktury albo --pozycja ID=23|8|5 dla każdej pozycji z listy)"
)


def _wskazowka_stawek(faktura_id: int, pozycje: list[_PozycjaWywozu]) -> str:
    """Polecenie, które potwierdza stawki podanych pozycji. Gdy wszystkie mają jedną stawkę, to `--stawka`. Gdy
    stawki się różnią, `--stawka` zapisałby jedną wszystkim pozycjom, więc każda dostaje `--pozycja ID=STAWKA` ze
    stawką, którą ma teraz. Gdy któraś pozycja nie ma stawki, wybór zależy od człowieka i podaje się ogólną komendę."""
    stawki = [poz.stawka_krajowa for poz in pozycje]
    if any(stawka is None for stawka in stawki):
        return _KOMENDA_STAWKI.format(faktura=faktura_id)
    if len(set(stawki)) == 1:
        wybor = f"--stawka {stawki[0]}"
        zakres = "potwierdza stawkę dla wszystkich pozycji faktury"
    else:
        wybor = " ".join(f"--pozycja {poz.id}={poz.stawka_krajowa}" for poz in pozycje)
        zakres = "potwierdza stawkę każdej pozycji z listy"
    return f"rejestr-vat stawka-krajowa --faktura {faktura_id} {wybor} --cena netto|brutto ({zakres})"


def rodzaj_wywozu(conn: sqlite3.Connection, faktura_sprzedazy_id: int) -> RodzajDowodu:
    """Czy faktura jest w rejestrze dostawą WDT (k_21) czy eksportem (k_22). Bez takiego wiersza odmowa."""
    wiersz = conn.execute(
        "SELECT k_21, k_22 FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?",
        (faktura_sprzedazy_id,),
    ).fetchone()
    if wiersz is None or (wiersz[0] is None and wiersz[1] is None):
        raise NieprawidloweDaneError(
            f"Faktura id={faktura_sprzedazy_id} nie ma dostawy WDT ani eksportu w rejestrze VAT.",
            kod="rejestr_vat.stawka_krajowa_faktura",
        )
    return "WDT" if wiersz[0] is not None else "EKS"


def _pozycje_wywozu(conn: sqlite3.Connection, faktura_sprzedazy_id: int, rodzaj: str) -> list[_PozycjaWywozu]:
    """Pozycje faktury, które są dostawą ze stawką 0 % (`0 WDT` dla WDT, `0 EX` dla eksportu), z wpisaną
    stawką krajową. Tylko te pozycje dostają stawkę krajową; pozycje innych stawek w fakturze zostają."""
    return [
        _PozycjaWywozu(
            id=r[0],
            nazwa=r[1],
            netto=Decimal(r[2]),
            waluta=r[3],
            stawka_krajowa=r[4],
            do_potwierdzenia=bool(r[5]),
            cena_brutto=bool(r[6]),
        )
        for r in conn.execute(
            "SELECT p.id, p.nazwa, p.wartosc_netto, f.waluta, s.stawka_vat, s.do_potwierdzenia, s.cena_brutto "
            "FROM pozycja_faktury_sprzedazy p "
            "JOIN faktura_sprzedazy f ON f.id = p.faktura_id "
            "LEFT JOIN stawka_krajowa_pozycji s ON s.pozycja_faktury_id = p.id "
            "WHERE p.faktura_id = ? AND p.stawka_vat = ? ORDER BY p.lp",
            (faktura_sprzedazy_id, _STAWKA_DOWODU[rodzaj]),
        ).fetchall()
    ]


def _stan_stawki(poz: _PozycjaWywozu) -> str:
    if poz.stawka_krajowa is None:
        return "brak stawki"
    if poz.do_potwierdzenia:
        return f"stawka {poz.stawka_krajowa} % do potwierdzenia"
    return f"stawka {poz.stawka_krajowa} %"


def opis_pozycji_wywozu(conn: sqlite3.Connection, faktura_sprzedazy_id: int) -> str:
    """Lista pozycji `0 WDT` albo `0 EX` faktury z id, nazwą, netto i stanem stawki: to samo w wierszu poleceń,
    oknie i na stronie. Program nie wybiera stawki za użytkownika, więc lista tylko pokazuje, co wpisać."""
    _sprawdz_pierwotna(conn, faktura_sprzedazy_id)
    rodzaj = rodzaj_wywozu(conn, faktura_sprzedazy_id)
    pozycje = _pozycje_wywozu(conn, faktura_sprzedazy_id, rodzaj)
    if not pozycje:
        raise NieprawidloweDaneError(
            f"Faktura id={faktura_sprzedazy_id} nie ma pozycji {_STAWKA_DOWODU[rodzaj]}, do których wpisać stawkę.",
            kod="rejestr_vat.stawka_krajowa_faktura",
        )
    wiersze = [
        f"Pozycje {_STAWKA_DOWODU[rodzaj]} faktury id={faktura_sprzedazy_id} "
        "(stawkę wpisz dla każdej pozycji albo jedną dla całej faktury):"
    ]
    wiersze.extend(
        f"  id={poz.id} | {poz.nazwa} | netto {_zaokr(poz.netto)} {poz.waluta} | {_stan_stawki(poz)}"
        for poz in pozycje
    )
    wiersze.append(f"Wpisz: {_KOMENDA_STAWKI.format(faktura=faktura_sprzedazy_id)}.")
    return "\n".join(wiersze)


def _podziel_kwote(
    wagi: dict[tuple[str, bool], Decimal], kwota: Decimal, kurs: Decimal
) -> dict[str, Decimal] | None:
    """Podstawa i VAT po stawkach krajowych z kwoty ogniwa (k_21 albo k_22, w złotych), rozdzielonej wagami grup
    (stawka, cena brutto): netto pozycji albo różnice par korekty.

    Podział jest proporcjonalny do wag, reszta groszowa idzie na ostatnią grupę, więc suma K zawsze równa się kwocie
    ogniwa. Grupy o wadze zero nie wchodzą. Korekta, która jedną stawkę podnosi, a drugą obniża, może mieć sumę zero
    i mimo to zmieniać VAT, więc kwota grupy to wtedy różnica netto po kursie faktury, a nie udział w sumie. Gdy suma wag
    nie zgadza się z kwotą, wynik to None: nie wiadomo, na które stawki ją rozdzielić, więc wywołujący odmawia. VAT
    liczy się raz na stawkę, a cena brutto wyciąga podstawę z kwoty.
    """
    wagi = {klucz: waga for klucz, waga in wagi.items() if waga != 0}
    if not wagi:
        return {} if kwota == 0 else None
    razem = sum(wagi.values(), Decimal("0"))
    przeciwne = min(wagi.values()) < 0 < max(wagi.values())
    if przeciwne and abs(_zaokr(razem * kurs) - kwota) > Decimal("0.01") * len(wagi):
        return None
    if razem == 0 and not przeciwne:
        return None
    kwoty: dict[str, Decimal] = {}
    reszta = kwota
    grupy = list(wagi.items())
    for indeks, ((stawka, brutto), waga) in enumerate(grupy):
        if indeks == len(grupy) - 1:
            kwota_grupy = reszta
        else:
            kwota_grupy = _zaokr(waga * kurs if przeciwne else kwota * waga / razem)
            reszta -= kwota_grupy
        if brutto:
            # Cena zawiera podatek: podstawa to brutto x 100 / (100 + stawka), VAT to reszta do brutto.
            podstawa = _zaokr(kwota_grupy * _STO / (_STO + Decimal(stawka)))
            podatek = kwota_grupy - podstawa
        else:
            podstawa = kwota_grupy
            podatek = _zaokr(podstawa * Decimal(stawka) / _STO)
        kol_podstawa, kol_podatek = _KOLUMNY_KRAJOWE[stawka]
        kwoty[kol_podstawa] = kwoty.get(kol_podstawa, Decimal("0")) + podstawa
        kwoty[kol_podatek] = kwoty.get(kol_podatek, Decimal("0")) + podatek
    return kwoty


def _lista_pozycji(pozycje: list[_PozycjaWywozu]) -> str:
    return "; ".join(f"id={p.id} ({p.nazwa}, netto {_zaokr(p.netto)} {p.waluta})" for p in pozycje)


def _zdanie_brak_stawki(numer: str, rodzaj: str, okres: str, bez_stawki: list[_PozycjaWywozu]) -> str:
    return (
        f"Faktura {numer} ({rodzaj}) idzie do JPK za {okres} ze stawką krajową, a stawki nie ma dla pozycji: "
        f"{_lista_pozycji(bez_stawki)}. Dostawa nie wchodzi do JPK, dopóki stawki nie wpiszesz."
    )


def _zdanie_brak_stawki_vat_ue(numer: str, rodzaj: str, okres: str, bez_stawki: list[_PozycjaWywozu]) -> str:
    return (
        f"Faktura {numer} ({rodzaj}) za {okres} wchodzi ze stawką krajową, a stawki nie ma dla pozycji: "
        f"{_lista_pozycji(bez_stawki)}. Dostawa nie wchodzi do informacji VAT-UE za {okres}, bo VAT-UE nie niesie "
        "stawki krajowej."
    )


def _zdanie_potwierdzenia(
    numer: str, rodzaj: str, okres: str, do_potwierdzenia: list[_PozycjaWywozu]
) -> str:
    # Flaga z migracji 0341 wraca na każdy wiersz stawki wpisany przed pytaniem o cenę. Dotyczy też wierszy wpisanych
    # osobno dla każdej pozycji, więc powód to brak ceny, nie liczba pozycji.
    return (
        f"Faktura {numer} ({rodzaj}) ma stawkę krajową wpisaną bez pytania o cenę pozycji (netto albo brutto): "
        f"{_lista_pozycji(do_potwierdzenia)}. Dostawa nie wchodzi do JPK za {okres}, dopóki jej nie potwierdzisz."
    )


def _zdanie_stawki(
    numer: str,
    rodzaj: str,
    okres: str,
    bez_stawki: list[_PozycjaWywozu],
    do_potwierdzenia: list[_PozycjaWywozu],
) -> str:
    """Odmowa JPK dla dostawy, której stawka krajowa nie jest kompletna albo nie jest potwierdzona."""
    if bez_stawki:
        return _zdanie_brak_stawki(numer, rodzaj, okres, bez_stawki)
    return _zdanie_potwierdzenia(numer, rodzaj, okres, do_potwierdzenia)


def _zdanie_potwierdzenia_vat_ue(
    numer: str, rodzaj: str, okres: str, do_potwierdzenia: list[_PozycjaWywozu]
) -> str:
    """Uwaga VAT-UE o dostawie z niepotwierdzoną stawką. VAT-UE nie niesie stawki krajowej, więc samo potwierdzenie
    nie zmienia tej informacji i zdanie o niej nie może obiecywać wpisu."""
    return (
        f"Faktura {numer} ({rodzaj}) za {okres} ma stawkę krajową wpisaną bez pytania o cenę pozycji, która czeka na "
        f"potwierdzenie: {_lista_pozycji(do_potwierdzenia)}. Dostawa nie wchodzi do informacji VAT-UE za {okres}, "
        "bo VAT-UE nie niesie stawki krajowej."
    )


@dataclass(frozen=True)
class BrakWywozu:
    """Pozycja skrzynki o dostawie WDT albo eksportu, której dowodu albo stawki brakuje."""

    #: None dla WDT z przemieszczenia; wtedy `numer_przemieszczenia` wskazuje dokument WEW.
    faktura_sprzedazy_id: int | None
    #: 'brak_dowodu' (0 % jeszcze możliwe do terminu), 'korekta' (dowód po terminie),
    #: 'brak_stawki' (JPK wykazuje ze stawką krajową, a stawki nie ma), 'potwierdzenie_stawki' (stawka wpisana
    #: bez pytania o cenę, jeszcze niepotwierdzona).
    rodzaj_pozycji: str
    termin: date | None
    komunikat: str
    naprawa: str
    numer_przemieszczenia: str | None = None
    #: Okres stawki krajowej, z którego dostawę usuwa druga korekta. Odróżnia ją od korekty okresu obowiązku tej
    #: samej dostawy; None dla pozostałych pozycji.
    okres_stawki_krajowej: str | None = None
    #: Okres pliku JPK, który każe skorygować pozycję `korekta` (za ten okres wykazano dostawę 0 %). None dla pozostałych.
    okres_korekty: str | None = None
    #: Chwila (UTC) wpisu dowodu wywozu do programu według dziennika. None, gdy dziennik jej nie ma.
    chwila_wpisu_dowodu: str | None = None
    #: Korekta WDT za okres powstania obowiązku wymaga też VAT-UE. Dla pozostałych pozycji False.
    vat_ue: bool = False
    #: Korekta eksportu 0 % wykonywana ręcznie: znika dopiero przy złożeniu JPK za ten okres, które nie jest pierwsze.
    kolejne_zlozenie: bool = False


def _zdanie_vat_ue(okres: str) -> str:
    """Naprawa WDT w informacji VAT-UE za miesiąc powstania obowiązku: złożenie, gdy jej nie było,
    korekta VAT-UEK, gdy już została złożona. Program nie wie, co wysłano, więc pokazuje oba przypadki."""
    return f"złóż VAT-UE za {okres}, a jeśli była już złożona, korektę VAT-UEK za {okres}"


def chwila_wpisu_dowodu_przemieszczenia(conn: sqlite3.Connection, numer: str) -> str | None:
    """Chwila (UTC), w której dowód wywozu WEW `numer` wpisano do programu (dziennik `rejestr_vat.przemieszczenie.dowod`).
    Brak wpisu to None: program nie zgaduje, kiedy dowód do niego trafił, więc pozycja zostaje."""
    wiersz = conn.execute(
        "SELECT d.ts FROM dziennik_zdarzen d "
        "JOIN dowod_wywozu_przemieszczenia w ON w.id = d.encja_id "
        "JOIN rejestr_vat_przemieszczenie p ON p.id = w.przemieszczenie_id "
        "WHERE d.operacja = 'rejestr_vat.przemieszczenie.dowod' AND d.encja = 'dowod_wywozu_przemieszczenia' "
        "AND p.dowod_sprzedazy = ? ORDER BY d.id DESC LIMIT 1",
        (numer,),
    ).fetchone()
    return None if wiersz is None else str(wiersz[0])


def _chwila_wpisu_dowodu_lancucha(conn: sqlite3.Connection, lancuch: _Lancuch, rodzaj: str) -> str | None:
    """Chwila (UTC) wpisu dowodu wywozu, z którego łańcuch ma datę dowodu: pierwszy aktywny dowód tego rodzaju po
    `data_otrzymania, id`, tak jak w `faktura_z_dowodem_lancucha`. Brak wpisu w dzienniku to None."""
    znaki = ", ".join("?" for _ in lancuch.czlonkowie)
    dowod = conn.execute(
        f"SELECT id FROM dowod_wdt_eksportu WHERE wycofane_dnia IS NULL AND rodzaj = ? "
        f"AND faktura_sprzedazy_id IN ({znaki}) ORDER BY data_otrzymania, id LIMIT 1",
        (rodzaj, *lancuch.czlonkowie),
    ).fetchone()
    if dowod is None:
        return None
    wpis = conn.execute(
        "SELECT ts FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat_dowod_zapisany' "
        "AND encja = 'dowod_wdt_eksportu' AND encja_id = ? ORDER BY id DESC LIMIT 1",
        (dowod[0],),
    ).fetchone()
    return None if wpis is None else str(wpis[0])


def brakujace_wywozu(conn: sqlite3.Connection, dzisiaj: date) -> tuple[BrakWywozu, ...]:
    """Brak dowodu wywozu z terminem, dowód po terminie (korekta) i brak stawki krajowej. Jeden wpis na łańcuch i rodzaj,
    liczony od korzenia: dowód i stawki towaru są jedne dla całego łańcucha."""
    pozycje: list[BrakWywozu] = []
    for lancuch, rodzaj in [(ln, r) for ln in _lancuchy(conn) for r in ln.rodzaje()]:
        fid = _naprawa_id(conn, lancuch, rodzaj)
        okres = lancuch.okres
        numer = str(lancuch.korzen["dowod_sprzedazy"])
        kwartalny = okres_kwartalny(conn, okres)
        okres_terminu = _okres_pierwszy(okres, kwartalny=kwartalny)
        dowod = lancuch.dowody.get(rodzaj)
        wykazania_pozycji = wykazania(rodzaj, okres, kwartalny=kwartalny, dowod=dowod)
        if dowod is None:
            okres_wykazania = wykazania_pozycji[0].okres
            termin_pierwszy = termin_deklaracji(_okres_pierwszy(okres, kwartalny=kwartalny))
            termin = termin_pierwszy if dzisiaj <= termin_pierwszy else termin_deklaracji(okres_wykazania)
            if dzisiaj <= termin:
                pozycje.append(
                    BrakWywozu(
                        fid,
                        "brak_dowodu",
                        termin,
                        f"Brak dowodu wywozu dla faktury {numer} ({okres}), a dowód przyjęty do terminu "
                        f"{termin:%d.%m.%Y} daje stawkę 0 %.",
                        f"rejestr-vat dowod-wdt --faktura {fid} --rodzaj {rodzaj} --data-otrzymania RRRR-MM-DD "
                        "--dokument NUMER",
                    )
                )
        elif dowod > termin_deklaracji(okres) and dowod <= termin_deklaracji(okres_terminu):
            chwila = _chwila_wpisu_dowodu_lancucha(conn, lancuch, rodzaj)
            # Ewidencja za miesiąc powstania obowiązku idzie przed końcem kwartału (art. 109 ust. 3c), więc
            # dowód po jej terminie wymaga korekty tego pliku, także gdy deklaracja kwartalna jeszcze trwa.
            # Dotyczy WDT i eksportu: oba wykazuje się w ewidencji za miesiąc powstania obowiązku.
            pozycje.append(
                BrakWywozu(
                    fid,
                    "korekta",
                    None,
                    f"Dowód wywozu dla faktury {numer} przyszedł po terminie pliku za {okres} "
                    f"({termin_deklaracji(okres):%d.%m.%Y}), a przed terminem deklaracji za {okres_terminu}. "
                    f"Wywóz jest w ewidencji za {okres} ze stawką 0 %, więc jeśli plik za {okres} już poszedł "
                    "bez niego, trzeba go skorygować.",
                    (
                        f"złóż korektę JPK za {okres} (jeśli plik już poszedł); {_zdanie_vat_ue(okres)}"
                        if rodzaj == "WDT"
                        else f"złóż korektę JPK za {okres}, jeśli plik już poszedł"
                    ),
                    okres_korekty=okres,
                    chwila_wpisu_dowodu=chwila,
                    vat_ue=rodzaj == "WDT",
                )
            )
        elif rodzaj == "WDT" and dowod > termin_deklaracji(okres_terminu):
            chwila = _chwila_wpisu_dowodu_lancucha(conn, lancuch, rodzaj)
            pozycje.append(
                BrakWywozu(
                    fid,
                    "korekta",
                    None,
                    f"Dowód wywozu dla faktury {numer} przyszedł po terminie za {okres_terminu}, więc JPK za "
                    f"{okres} wykazuje dostawę ze stawką 0 % korektą (art. 42 ust. 12a ustawy o VAT).",
                    f"złóż korektę JPK za {okres}; {_zdanie_vat_ue(okres)}",
                    okres_korekty=okres,
                    chwila_wpisu_dowodu=chwila,
                    vat_ue=True,
                )
            )
            okres_nastepny = _okres_nastepny(rodzaj, okres_terminu, kwartalny=kwartalny)
            if dowod > termin_deklaracji(okres_nastepny):
                pozycje.append(
                    BrakWywozu(
                        fid,
                        "korekta",
                        None,
                        f"Dowód wywozu dla faktury {numer} przyszedł po terminie za {okres_nastepny}, więc tam dostawa "
                        f"była ze stawką krajową (art. 42 ust. 12 pkt 2). Wykazana już za {okres} ze stawką "
                        f"0 %, więc korekta JPK za {okres_nastepny} usuwa stawkę krajową (art. 42 ust. 12a).",
                        f"złóż korektę JPK za {okres_nastepny}",
                        okres_stawki_krajowej=okres_nastepny,
                        okres_korekty=okres_nastepny,
                        chwila_wpisu_dowodu=chwila,
                    )
                )
        elif rodzaj == "EKS" and not wykazania_pozycji[0].zerowa:
            chwila = _chwila_wpisu_dowodu_lancucha(conn, lancuch, rodzaj)
            korekta = okres_korekty(rodzaj, okres, kwartalny=kwartalny, dowod=dowod)
            pozycje.append(
                BrakWywozu(
                    fid,
                    "korekta",
                    None,
                    f"Dowód wywozu dla faktury {numer} przyszedł po terminie, więc JPK za {wykazania_pozycji[0].okres} "
                    f"wykazuje stawkę krajową. Stawkę 0 % wykazuje się korektą za {korekta}; "
                    "program korekty nie generuje.",
                    f"korekta 0 % za {korekta} (wykonaj ręcznie)",
                    okres_korekty=korekta,
                    chwila_wpisu_dowodu=chwila,
                    kolejne_zlozenie=True,
                )
            )
        for ogniwo in lancuch.ogniwa:
            ogniwo_id = int(ogniwo["faktura_sprzedazy_id"])
            if dowod is None or lancuch.typy.get(ogniwo_id) != 2 or _rodzaj_wiersza(ogniwo) != rodzaj:
                continue
            for okres_korekty_faktury, zerowa in _umiejscowienia(conn, lancuch, ogniwo, dowod):
                # Okres korzenia ma własny wpis wyżej, więc tu idzie tylko plik za inny miesiąc.
                if zerowa and okres_korekty_faktury != okres and dowod > termin_deklaracji(okres_korekty_faktury):
                    chwila = _chwila_wpisu_dowodu_lancucha(conn, lancuch, rodzaj)
                    pozycje.append(
                        BrakWywozu(
                            ogniwo_id,
                            "korekta",
                            None,
                            f"Dowód wywozu dla faktury {numer} przyszedł po terminie pliku za {okres_korekty_faktury}, więc "
                            f"korekta {ogniwo['dowod_sprzedazy']} wchodzi tam ze stawką 0 %.",
                            f"złóż korektę JPK za {okres_korekty_faktury}, jeśli plik już poszedł",
                            okres_korekty=okres_korekty_faktury,
                            chwila_wpisu_dowodu=chwila,
                        )
                    )
        pozycje_stawki = _pozycje_wywozu(conn, lancuch.korzen_id, rodzaj)
        bez_stawki = [poz for poz in pozycje_stawki if poz.stawka_krajowa is None]
        do_potwierdzenia = [poz for poz in pozycje_stawki if poz.do_potwierdzenia]
        for wyk in wykazania_pozycji:
            if wyk.zerowa:
                continue
            if bez_stawki:
                pozycje.append(
                    BrakWywozu(
                        fid,
                        "brak_stawki",
                        termin_deklaracji(wyk.okres),
                        _zdanie_brak_stawki(numer, rodzaj, wyk.okres, bez_stawki),
                        _KOMENDA_STAWKI.format(faktura=lancuch.korzen_id),
                    )
                )
            elif do_potwierdzenia:
                # Polecenie idzie z obecnymi stawkami pozycji: przy różnych stawkach `--stawka` zmieniłby je wszystkie.
                pozycje.append(
                    BrakWywozu(
                        fid,
                        "potwierdzenie_stawki",
                        termin_deklaracji(wyk.okres),
                        _zdanie_potwierdzenia(numer, rodzaj, wyk.okres, do_potwierdzenia),
                        _wskazowka_stawek(lancuch.korzen_id, pozycje_stawki),
                    )
                )
    return tuple(pozycje)


#: WDT z przemieszczenia wraz z dowodem wywozu i stawką krajową. Ta sama reguła co dla WDT z faktury
#: (`wykazania`, art. 42 ust. 12 i 14 ustawy o VAT); JPK, skrzynka i odmowy czytają ją stąd.
_SQL_WYWOZY_PRZEMIESZCZEN = """
SELECT p.*, d.data_otrzymania AS data_dowodu
FROM rejestr_vat_przemieszczenie p
LEFT JOIN dowod_wywozu_przemieszczenia d ON d.przemieszczenie_id = p.id
WHERE p.rodzaj = 'wdt' AND p.anulowany_powod IS NULL AND p.okres BETWEEN ? AND ?
ORDER BY p.id
"""

#: Komenda, którą program podaje przy braku stawki krajowej dla przemieszczenia; `{numer}` to numer WEW.
_KOMENDA_STAWKI_PRZEMIESZCZENIA = "rejestr-vat przemieszczenie-stawka --numer {numer} --stawka 23|8|5"


def _wywozy_przemieszczen(conn: sqlite3.Connection, od: str, do: str) -> list[sqlite3.Row]:
    # Kursor z własną fabryką wierszy: połączenie wołającego zostaje bez zmiany.
    kursor = conn.cursor()
    kursor.row_factory = sqlite3.Row
    return kursor.execute(_SQL_WYWOZY_PRZEMIESZCZEN, (od, do)).fetchall()


def _dowod_przemieszczenia(w: sqlite3.Row) -> date | None:
    return None if w["data_dowodu"] is None else date.fromisoformat(w["data_dowodu"])


def _wykazania_przemieszczenia(w: sqlite3.Row, *, kwartalny: bool) -> tuple[Wykazanie, ...]:
    """Okres i stawka WDT z przemieszczenia. Przemieszczenie zapisane przed migracją 0424 bez dowodu i bez
    stawki zostaje przy 0 %, jak było wykazane: zmianę stawki wpisuje człowiek (dowód albo stawka krajowa)."""
    dowod = _dowod_przemieszczenia(w)
    if dowod is None and w["zapisany_przed_0424"] == 1 and w["stawka_krajowa"] is None:
        return (Wykazanie(okres=w["okres"], zerowa=True),)
    return wykazania("WDT", w["okres"], kwartalny=kwartalny, dowod=dowod)


def _kwoty_krajowe_przemieszczenia(stawka: str, wartosc: Decimal) -> dict[str, Decimal]:
    """Podstawa i VAT ze stawką krajową dla przemieszczenia: podstawa to kwota z przemieszczenia, VAT liczy się raz."""
    kol_podstawa, kol_podatek = _KOLUMNY_KRAJOWE[stawka]
    return {kol_podstawa: wartosc, kol_podatek: _zaokr(wartosc * Decimal(stawka) / _STO)}


def _moze_wypasc_w(w: sqlite3.Row, okres: str) -> bool:
    """Czy przemieszczenie może wykazać się w `okres` przy którejkolwiek z dwóch metod JPK (miesięcznej, kwartalnej)."""
    return any(
        wyk.okres == okres for kwartalna in (False, True) for wyk in _wykazania_przemieszczenia(w, kwartalny=kwartalna)
    )


def _odmow_nieznanej_metody(w: sqlite3.Row, okres: str) -> NieprawidloweDaneError:
    """Odmowa przy WDT z przemieszczenia, którego metody JPK za miesiąc obowiązku nie znamy. Jedna treść dla
    wszystkich ścieżek: z numerem WEW, miesiącem obowiązku i miesiącem, w którym program nie zgaduje."""
    return NieprawidloweDaneError(
        _zdanie_nieznanej_metody(w["dowod_sprzedazy"], "WDT", w["okres"], okres),
        kod="rejestr_vat.metoda_jpk_nieznana",
    )


def _sprawdz_metode_przemieszczenia(conn: sqlite3.Connection, w: sqlite3.Row, okres: str) -> None:
    """Uwagi i wykluczenia VAT-UE nie zgadują metody JPK: przy nieznanej metodzie i możliwym wykazaniu w `okres` odmawiają
    tą samą wiadomością co `wywoz_przemieszczen_do_okresu`, z numerem WEW."""
    if _metoda_okresu_wiersza(conn, w["okres"]) is None and _moze_wypasc_w(w, okres):
        raise _odmow_nieznanej_metody(w, okres)


def wywoz_przemieszczen_do_okresu(
    conn: sqlite3.Connection, okres: str, *, dla_jpk: bool = True
) -> tuple[tuple[tuple[sqlite3.Row, dict[str, Decimal]], ...], tuple[str, ...]]:
    """WDT z przemieszczeń wykazane w `okres`, z kwotami K, oraz odmowy pozycji bez stawki krajowej.

    Dowód przed terminem daje 0 % w okresie obowiązku (`k_21` przemieszczenia). Bez dowodu, albo z dowodem po
    terminie, dostawa wypada z okresu obowiązku i idzie do okresu z art. 42 ust. 12 ze stawką krajową, jak
    WDT z faktury. Przemieszczenie sprzed migracji 0424 bez dowodu i stawki zostaje przy 0 %. `dla_jpk=False`
    daje zdanie dla VAT-UE: bez słowa o JPK.
    """
    wiersze: list[tuple[sqlite3.Row, dict[str, Decimal]]] = []
    odmowy: list[str] = []
    for w in _wywozy_przemieszczen(conn, _przesun_okres(okres, -5), okres):
        kwota = Decimal(w["k_21"])
        # Metoda z okresu obowiązku WEW, tak jak dla faktury w `wywoz_do_okresu`.
        metoda = _metoda_okresu_wiersza(conn, w["okres"])
        if metoda is None:
            # Metody nie znamy: wiersz wchodzi do `okres` tylko przy jednej z dwóch, więc odmawiamy zamiast zgadywać miesiąc.
            if _moze_wypasc_w(w, okres):
                odmowy.append(_zdanie_nieznanej_metody(w["dowod_sprzedazy"], "WDT", w["okres"], okres))
            continue
        for wyk in _wykazania_przemieszczenia(w, kwartalny=metoda):
            if wyk.okres != okres:
                continue
            if wyk.zerowa:
                kwoty = {"k_21": kwota}
            elif w["stawka_krajowa"] is None:
                numer = w["dowod_sprzedazy"]
                komenda = _KOMENDA_STAWKI_PRZEMIESZCZENIA.format(numer=numer)
                odmowy.append(
                    f"Przemieszczenie {numer} (WDT) idzie do JPK za {okres} ze stawką krajową, a stawki nie ma. "
                    f"Dostawa nie wchodzi do JPK, dopóki stawki nie wpiszesz: {komenda}."
                    if dla_jpk
                    else f"Przemieszczenie {numer} (WDT, {Decimal(w['wartosc'])} zł z {w['okres']}) za {okres} "
                    f"wchodzi ze stawką krajową, a stawki nie ma, więc nie wchodzi do informacji VAT-UE za {okres}, "
                    "bo VAT-UE nie niesie stawki krajowej. Stawka krajowa nie zmienia tej informacji, a JPK za "
                    f"{okres} odmawia, dopóki stawki nie ma."
                )
                continue
            else:
                kwoty = _kwoty_krajowe_przemieszczenia(w["stawka_krajowa"], kwota)
            wiersze.append((w, kwoty))
    return tuple(wiersze), tuple(odmowy)


def brakujace_wywozu_przemieszczen(conn: sqlite3.Connection, dzisiaj: date) -> tuple[BrakWywozu, ...]:
    """Dowód i stawka dla WDT z przemieszczeń: to samo co `brakujace_wywozu` dla faktury, z numerem WEW zamiast
    faktury. Przemieszczenie sprzed migracji 0424 bez dowodu i stawki dostaje pozycję do uzupełnienia."""
    pozycje: list[BrakWywozu] = []
    for w in _wywozy_przemieszczen(conn, "0000-00", "9999-12"):
        numer = w["dowod_sprzedazy"]
        okres = w["okres"]
        kwartalny = okres_kwartalny(conn, okres)
        okres_terminu = _okres_pierwszy(okres, kwartalny=kwartalny)
        dowod = _dowod_przemieszczenia(w)
        wykazania_pozycji = _wykazania_przemieszczenia(w, kwartalny=kwartalny)
        naprawa_dowodu = f"rejestr-vat przemieszczenie-dowod --numer {numer} --data-otrzymania RRRR-MM-DD --dokument NUMER"
        if dowod is None:
            if w["zapisany_przed_0424"] == 1 and w["stawka_krajowa"] is None:
                pozycje.append(
                    BrakWywozu(
                        None,
                        "brak_dowodu",
                        None,
                        f"Przemieszczenie {numer} ({okres}) zapisano przed migracją 0424 i nie ma dowodu wywozu ani "
                        "stawki krajowej. JPK wykazuje je ze stawką 0 % tak jak dotąd, dopóki nie wpiszesz jednego z nich.",
                        f"{naprawa_dowodu} albo {_KOMENDA_STAWKI_PRZEMIESZCZENIA.format(numer=numer)}",
                        numer_przemieszczenia=numer,
                    )
                )
                continue
            okres_wykazania = wykazania_pozycji[0].okres
            termin_pierwszy = termin_deklaracji(okres_terminu)
            termin = termin_pierwszy if dzisiaj <= termin_pierwszy else termin_deklaracji(okres_wykazania)
            if dzisiaj <= termin:
                pozycje.append(
                    BrakWywozu(
                        None,
                        "brak_dowodu",
                        termin,
                        f"Brak dowodu wywozu dla przemieszczenia {numer} ({okres}), a dowód przyjęty do terminu "
                        f"{termin:%d.%m.%Y} daje stawkę 0 %.",
                        naprawa_dowodu,
                        numer_przemieszczenia=numer,
                    )
                )
        # Dowód po terminie ewidencji miesiąca, a przed terminem deklaracji kwartału, to `korekty_ewidencji_wdt`:
        # ta pozycja skrzynki znika po złożeniu JPK_V7K za ten miesiąc.
        elif dowod > termin_deklaracji(okres_terminu):
            chwila = chwila_wpisu_dowodu_przemieszczenia(conn, numer)
            pozycje.append(
                BrakWywozu(
                    None,
                    "korekta",
                    None,
                    f"Dowód wywozu dla przemieszczenia {numer} przyszedł po terminie za {okres_terminu}, więc JPK za "
                    f"{okres} wykazuje dostawę ze stawką 0 % korektą (art. 42 ust. 12a ustawy o VAT).",
                    f"złóż korektę JPK za {okres}; {_zdanie_vat_ue(okres)}",
                    numer_przemieszczenia=numer,
                    okres_korekty=okres,
                    chwila_wpisu_dowodu=chwila,
                    vat_ue=True,
                )
            )
            # Tak jak dla faktury: dowód po terminie okresu następnego znaczy, że tam dostawa była ze stawką krajową,
            # a korekta tego okresu ją usuwa (art. 42 ust. 12 pkt 2 i 12a ustawy o VAT).
            okres_nastepny = _okres_nastepny("WDT", okres_terminu, kwartalny=kwartalny)
            if dowod > termin_deklaracji(okres_nastepny):
                pozycje.append(
                    BrakWywozu(
                        None,
                        "korekta",
                        None,
                        f"Dowód wywozu dla przemieszczenia {numer} przyszedł po terminie za {okres_nastepny}, więc tam "
                        f"dostawa była ze stawką krajową (art. 42 ust. 12 pkt 2). Wykazana już za {okres} ze stawką "
                        f"0 %, więc korekta JPK za {okres_nastepny} usuwa stawkę krajową (art. 42 ust. 12a).",
                        f"złóż korektę JPK za {okres_nastepny}",
                        numer_przemieszczenia=numer,
                        okres_stawki_krajowej=okres_nastepny,
                        okres_korekty=okres_nastepny,
                        chwila_wpisu_dowodu=chwila,
                    )
                )
        for wyk in wykazania_pozycji:
            if wyk.zerowa:
                continue
            if w["stawka_krajowa"] is None:
                pozycje.append(
                    BrakWywozu(
                        None,
                        "brak_stawki",
                        termin_deklaracji(wyk.okres),
                        f"Przemieszczenie {numer} idzie do JPK za {wyk.okres} ze stawką krajową, a stawki nie ma. "
                        "Dostawa nie wchodzi do JPK, dopóki stawki nie wpiszesz.",
                        _KOMENDA_STAWKI_PRZEMIESZCZENIA.format(numer=numer),
                        numer_przemieszczenia=numer,
                    )
                )
    return tuple(pozycje)


def wdt_przemieszczen_bez_wykazania(conn: sqlite3.Connection, okres: str) -> tuple[tuple[str, Decimal], ...]:
    """WDT z przemieszczenia, którego obowiązek przypada w `okres`, a w tym okresie nie wykazuje się ze stawką 0 %
    (dowód nie przyszedł przed terminem, także gdy dostawę przeniesiono ze stawką krajową). Takie wiersze nie wchodzą
    do informacji VAT-UE za ten okres, tak jak WDT z faktury bez dowodu. Zwraca numer WEW i kwotę podstawy.

    Metodę liczy z okresu obowiązku wiersza. Gdy jej nie ma, odmawia wyjątkiem, zamiast pominąć wiersz."""
    wynik: list[tuple[str, Decimal]] = []
    for w in _wywozy_przemieszczen(conn, okres, okres):
        kwartalny = _metoda_okresu_wiersza(conn, w["okres"])
        if kwartalny is None:
            raise _odmow_nieznanej_metody(w, okres)
        if not any(wyk.zerowa and wyk.okres == okres for wyk in _wykazania_przemieszczenia(w, kwartalny=kwartalny)):
            wynik.append((w["dowod_sprzedazy"], Decimal(w["k_21"])))
    return tuple(wynik)


def uwagi_przemieszczen_do_okresu(conn: sqlite3.Connection, okres: str, *, bez_dowodu: bool = True) -> tuple[str, ...]:
    """Uwagi o WDT z przemieszczenia dla JPK i VAT-UE za `okres`: brak dowodu wywozu w miesiącu obowiązku, dowód po
    terminie (korekta z art. 42 ust. 12a ustawy o VAT) i dostawa, która wypada z okresu stawki krajowej. Żadna nie
    blokuje pliku ani informacji, z jednym wyjątkiem: nieznana metoda JPK przy wierszu, który może wypaść w `okres`, odmawia
    (ta sama odmowa co w `wywoz_przemieszczen_do_okresu`). `bez_dowodu=False` pomija brak dowodu: VAT-UE wymienia go w `wykluczone`."""
    uwagi: list[str] = []
    for w in _wywozy_przemieszczen(conn, _przesun_okres(okres, -5), okres):
        numer = w["dowod_sprzedazy"]
        okres_obowiazku = w["okres"]
        wartosc = Decimal(w["wartosc"])
        dowod = _dowod_przemieszczenia(w)
        _sprawdz_metode_przemieszczenia(conn, w, okres)
        kwartalny = _metoda_okresu_wiersza(conn, okres_obowiazku)
        if kwartalny is None:
            continue
        okres_bez_dowodu = wykazania("WDT", okres_obowiazku, kwartalny=kwartalny, dowod=None)[0].okres
        w_okresie = [wyk for wyk in _wykazania_przemieszczenia(w, kwartalny=kwartalny) if wyk.okres == okres]
        if bez_dowodu and okres_obowiazku == okres and not w_okresie:
            uwagi.append(
                f"WDT {numer} ({wartosc} zł) z {okres} nie wchodzi do JPK ani VAT-UE za {okres}: brak dowodu wywozu "
                "(art. 42 ust. 1 pkt 2 ustawy o VAT). Wykaże się ją ze stawką krajową za "
                f"{okres_bez_dowodu}, jeżeli dowodu nie będzie przed terminem deklaracji za {okres_bez_dowodu}. "
                f"Wpisz dowód: `rejestr-vat przemieszczenie-dowod --numer {numer} --data-otrzymania RRRR-MM-DD "
                "--dokument TEKST`."
            )
        if okres_obowiazku == okres and any(wyk.korekta for wyk in w_okresie):
            uwagi.append(
                f"WDT {numer} ({wartosc} zł) z {okres}: dowód wywozu przyszedł po terminie deklaracji za {okres}, "
                "więc 0 % wykazuje się korektą tej deklaracji i informacji podsumowującej (art. 42 ust. 12a ustawy o VAT)."
            )
        # Kwartalnik: dowód po terminie ewidencji za miesiąc obowiązku, a przed terminem deklaracji kwartału. Plik za
        # ten miesiąc poszedł bez dowodu, więc 0 % wraca korektą ewidencji. Po terminie kwartału wykazanie ma `korekta`.
        if (
            okres_obowiazku == okres
            and dowod is not None
            and dowod > termin_deklaracji(okres_obowiazku)
            and any(wyk.zerowa and not wyk.korekta for wyk in w_okresie)
        ):
            uwagi.append(
                f"WDT {numer} ({wartosc} zł) z {okres}: dowód wywozu przyszedł po terminie ewidencji za {okres}, a "
                f"przed terminem deklaracji kwartału, więc 0 % wykazuje się korektą JPK_V7K za {okres} i VAT-UE za "
                f"{okres} (art. 42 ust. 12a ustawy o VAT)."
            )
        # Dowód przed terminem okresu stawki krajowej nic nie cofa: tam dostawy nie było.
        po_terminie_okresu = dowod is not None and dowod > termin_deklaracji(okres)
        if okres_bez_dowodu == okres and po_terminie_okresu and not w_okresie:
            uwagi.append(
                f"WDT {numer} ({wartosc} zł) z {okres_obowiazku} wypada z {okres}: dowód przyszedł po terminie "
                f"deklaracji za {okres}, a dostawę wykazuje się za miesiąc obowiązku (art. 42 ust. 12a ustawy o VAT). "
                f"Jeżeli za {okres} złożono deklarację ze stawką krajową, trzeba ją skorygować."
            )
    return tuple(uwagi)


@dataclass(frozen=True)
class KorektaEwidencjiWdt:
    """WDT kwartalnika, której dowód przyszedł po terminie ewidencji za miesiąc obowiązku, a przed terminem deklaracji
    kwartału. Plik za ten miesiąc poszedł bez dowodu, więc 0 % idzie korektą JPK_V7K za `okres` (art. 42 ust. 12a)."""

    dowod_sprzedazy: str
    okres: str
    wartosc: Decimal
    dowod: date


def korekty_ewidencji_wdt(conn: sqlite3.Connection) -> tuple[KorektaEwidencjiWdt, ...]:
    """WDT z przemieszczenia, które kwartalny podatnik koryguje w ewidencji JPK_V7K za miesiąc obowiązku: dowód po
    terminie tej ewidencji i nie później niż termin deklaracji kwartału. Dowód przed terminem ewidencji nic nie cofa,
    a po terminie deklaracji kwartału wraca korektą z `wykazania` (art. 42 ust. 12a ustawy o VAT). Skrzynka pokazuje te
    korekty, dopóki po dowodzie nie złożono JPK_V7K za miesiąc obowiązku."""
    wynik: list[KorektaEwidencjiWdt] = []
    for w in _wywozy_przemieszczen(conn, "0000-00", "9999-12"):
        okres = w["okres"]
        dowod = _dowod_przemieszczenia(w)
        if dowod is None or not okres_kwartalny(conn, okres):
            continue
        if termin_deklaracji(okres) < dowod <= termin_deklaracji(_koniec_kwartalu(okres)):
            wynik.append(
                KorektaEwidencjiWdt(
                    dowod_sprzedazy=w["dowod_sprzedazy"], okres=okres, wartosc=Decimal(w["wartosc"]), dowod=dowod
                )
            )
    return tuple(wynik)


def zapisz_stawke_krajowa(
    conn: sqlite3.Connection,
    *,
    faktura_sprzedazy_id: int,
    cena: str | None,
    stawka_vat: str | None = None,
    stawki_pozycji: Mapping[int, str] | None = None,
) -> None:
    """Stawka krajowa dla dostawy WDT albo eksportu, osobno dla każdej pozycji `0 WDT` / `0 EX`.

    `cena` mówi, czy kwota pozycji jest netto, czy brutto (zawiera podatek krajowy). Wpisuje ję użytkownik;
    bez niej nic nie zapisuje, bo od tego zależy podstawa i VAT.


    Jedno z wejść, nie oba: `stawka_vat` to skrót, który wpisuje tę samą stawkę przy każdej pozycji
    wywozu faktury; `stawki_pozycji` (id pozycji -> stawka) to stawka dla każdej pozycji z osobna. Stawkę
    wpisuje człowiek, bo zależy od towaru (art. 41 ust. 7a, art. 42 ust. 12 ustawy o VAT). Program jej nie
    zgaduje: brak stawki dla którejś pozycji wywozu odmawia przed zapisem czegokolwiek.
    """
    if cena not in ("netto", "brutto"):
        raise NieprawidloweDaneError(
            f"Podaj, czy cena pozycji jest netto czy brutto (cena {cena!r}). Nic nie zapisano.",
            kod="rejestr_vat.stawka_krajowa_cena",
        )
    if stawka_vat is None and stawki_pozycji is None:
        raise NieprawidloweDaneError(
            "Brak stawki krajowej: podaj stawkę dla całej faktury albo stawkę każdej pozycji 0 WDT albo 0 EX.",
            kod="rejestr_vat.stawka_krajowa_wejscie",
        )
    if stawka_vat is not None and stawki_pozycji is None:
        _sprawdz_stawke(stawka_vat)
    elif stawki_pozycji is not None and stawka_vat is None:
        for stawka in stawki_pozycji.values():
            _sprawdz_stawke(stawka)
    else:
        raise NieprawidloweDaneError(
            "Podaj jedno: stawkę dla całej faktury albo stawki każdej pozycji, nie oba naraz.",
            kod="rejestr_vat.stawka_krajowa_wejscie",
        )
    _sprawdz_pierwotna(conn, faktura_sprzedazy_id)
    rodzaj = rodzaj_wywozu(conn, faktura_sprzedazy_id)
    pozycje = _pozycje_wywozu(conn, faktura_sprzedazy_id, rodzaj)
    if not pozycje:
        raise NieprawidloweDaneError(
            f"Faktura id={faktura_sprzedazy_id} nie ma pozycji {_STAWKA_DOWODU[rodzaj]}, do których wpisać stawkę.",
            kod="rejestr_vat.stawka_krajowa_faktura",
        )
    if stawka_vat is not None:
        wybrane = {poz.id: stawka_vat for poz in pozycje}
    else:
        assert stawki_pozycji is not None  # jedno z dwóch wejść jest ustawione (sprawdzone wyżej)
        obce = sorted(set(stawki_pozycji) - {poz.id for poz in pozycje})
        if obce:
            raise NieprawidloweDaneError(
                f"Pozycje id={', '.join(str(i) for i in obce)} nie są pozycjami {_STAWKA_DOWODU[rodzaj]} "
                f"faktury id={faktura_sprzedazy_id}.",
                kod="rejestr_vat.stawka_krajowa_pozycja",
            )
        bez_stawki = [poz for poz in pozycje if poz.id not in stawki_pozycji]
        if bez_stawki:
            # Art. 42 ust. 12 pkt 1 i 2 ustawy o VAT: stawka zależy od towaru, więc bez stawki dla każdej
            # pozycji dostawa nie wchodzi do JPK. Program nie wybiera stawki za część towarów.
            lista = _lista_pozycji(bez_stawki)
            raise NieprawidloweDaneError(
                f"Pozycje bez stawki krajowej: {lista}. Faktura nie została zapisana: wpisz stawkę dla każdej "
                "pozycji albo jedną dla całej faktury.",
                kod="rejestr_vat.stawka_krajowa_brak_pozycji",
            )
        wybrane = dict(stawki_pozycji)
    brutto = int(cena == "brutto")
    with transakcja(conn):
        for poz_id, stawka in wybrane.items():
            przed = conn.execute(
                "SELECT stawka_vat, do_potwierdzenia, cena_brutto FROM stawka_krajowa_pozycji "
                "WHERE pozycja_faktury_id = ?",
                (poz_id,),
            ).fetchone()
            conn.execute(
                "INSERT INTO stawka_krajowa_pozycji (pozycja_faktury_id, stawka_vat, cena_brutto) VALUES (?, ?, ?) "
                "ON CONFLICT(pozycja_faktury_id) DO UPDATE SET stawka_vat = excluded.stawka_vat, "
                "cena_brutto = excluded.cena_brutto, do_potwierdzenia = 0",
                (poz_id, stawka, brutto),
            )
            core_dziennik.zapisz(
                conn,
                operacja="rejestr_vat_stawka_krajowa",
                encja="stawka_krajowa_pozycji",
                encja_id=poz_id,
                dane_przed=None
                if przed is None
                else {"stawka_vat": przed[0], "do_potwierdzenia": przed[1], "cena_brutto": przed[2]},
                dane_po={"stawka_vat": stawka, "do_potwierdzenia": 0, "cena_brutto": brutto},
            )


def _sprawdz_pierwotna(conn: sqlite3.Connection, faktura_sprzedazy_id: int) -> None:
    """Stawkę krajową towaru wpisuje się na fakturze pierwotnej łańcucha: pozycje korekty jej nie nioszą (korekta
    kopiuje treść pozycji, a stawka jest cechą towaru). Wpis na korekcie odmawia, żeby nie trafił w inne miejsce."""
    rodzic = conn.execute(
        "SELECT koryguje_fakture_id FROM faktura_sprzedazy WHERE id = ?", (faktura_sprzedazy_id,)
    ).fetchone()
    if rodzic is None or rodzic[0] is None:
        return
    korzen = _korzen_faktury(
        {fid: kor for fid, kor, _typ in conn.execute(_SQL_LANCUCH_KOREKTY).fetchall()}, faktura_sprzedazy_id
    )
    raise NieprawidloweDaneError(
        f"Faktura id={faktura_sprzedazy_id} jest korektą: stawkę krajową wpisuje się na fakturze pierwotnej "
        f"id={korzen}, bo jest cechą towaru.",
        kod="rejestr_vat.stawka_krajowa_korekta",
    )


def _sprawdz_stawke(stawka_vat: str) -> None:
    if stawka_vat not in _KOLUMNY_KRAJOWE:
        raise NieprawidloweDaneError(
            f"Stawka krajowa {stawka_vat!r}: wpisz 23, 8 albo 5.", kod="rejestr_vat.stawka_krajowa"
        )


def parsuj_stawki_pozycji(tekst: str) -> dict[int, str]:
    """Stawki pozycji z tekstu `ID=STAWKA`, rozdzielonego spacją, przecinkiem albo średnikiem (np. `12=23 13=5`)."""
    wynik: dict[int, str] = {}
    for czesc in re.split(r"[\s,;]+", tekst.strip()):
        if not czesc:
            continue
        dopasowanie = re.fullmatch(r"(\d+)=(\S+)", czesc)
        if dopasowanie is None:
            raise NieprawidloweDaneError(
                f"Pozycja {czesc!r}: wpisz id pozycji i stawkę, np. 12=23.",
                kod="rejestr_vat.stawka_krajowa_pozycja",
            )
        poz_id = int(dopasowanie.group(1))
        if poz_id in wynik:
            raise NieprawidloweDaneError(
                f"Pozycja id={poz_id} jest podana dwa razy.", kod="rejestr_vat.stawka_krajowa_pozycja"
            )
        wynik[poz_id] = dopasowanie.group(2)
    return wynik
