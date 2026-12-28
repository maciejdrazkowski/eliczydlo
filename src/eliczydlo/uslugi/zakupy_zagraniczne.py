"""Faktura zakupu spoza KSeF od zagranicznego usługodawcy (import usług):
dodanie faktury, koszt w KPiR w złotych i wpisy w rejestrze VAT po obu
stronach — JEDNA funkcja dla wiersza poleceń, okna i strony (reguła 4
`AGENTS.md`).

Wszystko dzieje się w jednej transakcji: koszt w księdze, wiersz zakupu
(K_42/K_43) i wiersz sprzedażowej strony importu (K_27/K_28 albo K_29/K_30)
powstają razem albo wcale. Koszt bez wpisu w rejestrze daje deklarację
niezgodną z księgą, a wpis w rejestrze bez kosztu — podatek naliczony bez
pokrycia w księdze. Odmowa walidacji (brak kursu, brak daty wykonania, miesiąc
zamknięty, brak remanentu) pada przed zapisem albo wycofuje cały zapis.

Prawo do odliczenia VAT z importu (pełne, pojazd 50 %, proporcja z art. 90, brak)
wybiera człowiek przy zapisie i zapisuje na fakturze; faktury sprzed migracji 0216 go
nie mają, więc ich JPK odmawia do chwili `ustaw_odliczenie`. Podatnik nieczynny w VAT
(zwolniony albo niezarejestrowany, art. 88 ust. 4 ustawy o VAT) nie odlicza tego VAT:
koszt w KPiR zawiera go w całości, a VAT należny wykazuje się w VAT-9M (art. 99 ust. 9),
bez wiersza rejestru i bez JPK. Zmiana prawa po zaksięgowaniu przelicza koszt KPiR
jawnym wpisem korygującym.

Dostępna tylko dla podmiotu prowadzącego KPiR (`wymagaj_ksiege_podatkowej`): tor ksiąg
handlowych nie ma jeszcze dekretu importu usług.

Ta sama funkcja obsługuje dostawę towaru od podatnika bez siedziby w Polsce, dla której
nabywca jest podatnikiem (art. 17 ust. 1 pkt 5, `towar_art17=True`). Wtedy faktura ma flagę
`art17_dostawa`, a rejestr dostaje K_31/K_32 po stronie sprzedaży i K_42/K_43 po stronie zakupu
(`rejestr_vat.towar_art17`)."""

from __future__ import annotations

import shlex
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from eliczydlo.core.config import Konfiguracja
from eliczydlo.core import dziennik
from eliczydlo.core import zegar
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import parsuj_kwote, parsuj_proporcje_ulamek
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki.momenty import okres_miesieczny
from eliczydlo.rejestr_vat import import_uslug
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.rejestr_vat import nabycie as rv_nabycie
from eliczydlo.rejestr_vat import towar_art17
from eliczydlo.rejestr_vat.model import PrawoDoOdliczenia
from eliczydlo.terminarz.model import przesun_na_dzien_roboczy
from eliczydlo.uslugi import prawo_odliczenia
from eliczydlo.uslugi.eksport import eksportuj_po_zmianie
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from eliczydlo.uslugi.kpir import opis_kosztu_zakupu, wymagaj_ksiege_podatkowej, wymagaj_przed_zakonczeniem
from eliczydlo.uslugi.wejscie import operacja


@dataclass(frozen=True)
class WynikZakupuZagranicznego:
    faktura_zakupu_id: int
    kpir_wpis_id: int
    #: Wiersz strony sprzedażowej importu (K_27/K_28 albo K_29/K_30); `None`
    #: przy zwolnieniu u usługodawcy (art. 17 ust. 1k).
    rejestr_import_id: int | None
    #: Wiersz strony zakupowej (K_42/K_43); `None` przy zwolnieniu.
    rejestr_zakup_id: int | None
    #: Miesiąc księgi KPiR: miesiąc wystawienia, w którym ta ścieżka zawsze księguje.
    okres: str
    #: Miesiąc okresu VAT (dzień obowiązku podatkowego); `None` przy zwolnieniu.
    okres_vat: str | None
    #: Pola JPK_V7M, w które trafił import: 'K_29/K_30' albo 'K_27/K_28'; `None` przy zwolnieniu.
    pola_jpk: str | None
    netto_pln: Decimal
    #: Koszt zapisany w KPiR (netto w złotych, plus polski VAT sprzedawcy
    #: tylko przy wyborze użytkownika).
    koszt_pln: Decimal
    #: VAT należny z importu = VAT naliczony (K_30/K_28 = K_43); `None` przy zwolnieniu.
    podatek_import_pln: Decimal | None
    eksport: list[Path]
    #: Jedyny tekst o koszcie dla CLI, okna i strony (ten sam co przy KSeF).
    opis_kosztu: str
    #: Jedyny tekst o VAT importu dla CLI, okna i strony.
    opis_vat: str
    #: Podatnik nieczynny: VAT należny do wykazania w VAT-9M (art. 99 ust. 9 ustawy o VAT); `None` przy czynnym.
    vat_9m_pln: Decimal | None = None
    termin_vat_9m: date | None = None


def _opcjonalna_kwota(tekst: str | None) -> Decimal | None:
    if tekst is None or not tekst.strip():
        return None
    return parsuj_kwote(tekst)


def dzien_obowiazku(data_wykonania: str, data_wystawienia: str, data_zaplaty: str) -> date:
    """Dzień obowiązku podatkowego importu usług (wcześniejsza z dat wykonania
    i zapłaty). Kurs VAT bierze się z ostatniego dnia roboczego przed tym dniem;
    okno, strona i CLI pytają o kurs właśnie tym dniem."""
    return import_uslug.dzien_obowiazku(data_wykonania, data_wystawienia, data_zaplaty)


def _termin_vat_9m(dzien_obowiazku: date) -> date:
    """Termin deklaracji VAT-9M podatnika nieczynnego: 25. dzień miesiąca po miesiącu powstania
    obowiązku (art. 99 ust. 9 ustawy o VAT). Gdy 25. przypada na sobotę, niedzielę albo święto, termin
    przechodzi na następny dzień roboczy (art. 12 § 5 Ordynacji podatkowej), jak w pozostałych terminach VAT."""
    if dzien_obowiazku.month == 12:
        ustawowy = date(dzien_obowiazku.year + 1, 1, 25)
    else:
        ustawowy = date(dzien_obowiazku.year, dzien_obowiazku.month + 1, 25)
    return przesun_na_dzien_roboczy(ustawowy)


def _opis_vat(
    zakup: import_uslug.ZakupPozaKSeF, pola_jpk: str | None, podatek: Decimal | None, *, nieczynny: bool
) -> str:
    if not zakup.ma_import_vat:
        return (
            "Usługa zwolniona u usługodawcy (art. 17 ust. 1k ustawy o VAT): "
            "brak importu w JPK_V7M, brak K_27–K_30 i K_42/K_43."
        )
    if nieczynny:
        return (
            f"VAT należny z importu usług {podatek} zł do wykazania w VAT-9M za "
            f"{zakup.data_obowiazku.strftime('%Y-%m')}, termin {_termin_vat_9m(zakup.data_obowiazku).isoformat()} "
            "(art. 99 ust. 9 ustawy o VAT). Podatnik nieczynny nie odlicza tego VAT (art. 88 ust. 4), "
            "więc koszt w KPiR zawiera go w całości, a wiersz rejestru VAT i JPK_V7M nie powstają."
        )
    if zakup.vat_do_odliczenia_pln is None:
        odliczenie = "bez prawa do odliczenia, K_43 pusty"
    else:
        odliczenie = f"do odliczenia {zakup.vat_do_odliczenia_pln} zł (K_43)"
    return (
        f"Import usług w rejestrze VAT za {zakup.data_obowiazku.strftime('%Y-%m')}: {pola_jpk}, "
        f"VAT należny = naliczony {podatek} zł, {odliczenie} (dzień obowiązku {zakup.data_obowiazku.isoformat()}, "
        f"kurs VAT {zakup.kurs_vat} z tabeli {zakup.tabela_vat})."
    )


def _zdanie_o_zlozonym_okresie_zakupu(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> str:
    """Zakup wpisany w okresie ze złożonym JPK (albo wysłanym bez wyniku) nie jest odmawiany: obowiązku nie da się przesunąć,
    więc program mówi tylko, że wpis dotrze do pliku dopiero korektą. Zdanie o korekcie jest to samo co przy nabyciach
    (`rejestr_vat.nabycie.zdanie_o_korekcie_jpk`), więc `jpk wyslij` pojawia się tylko przy wysyłce z programu."""
    zdania = ""
    if kpir_model.czy_miesiac_zamkniety(conn, okres):
        # Wpis ma VAT w miesiącu obowiązku, więc zamknięty miesiąc obowiązku nie pozwala go wycofać: trzeba sprawdzić
        # albo skorygować plik JPK, a program nie zmienia zamkniętego miesiąca.
        zdania += (
            f" Miesiąc {okres} jest zamknięty: wpisu nie da się wycofać w programie. Sprawdź albo skoryguj plik JPK "
            "za ten miesiąc."
        )
    if rv_model.jpk_blokuje_wiersz(conn, okres):
        zdania += (
            f" JPK za {okres} jest już złożony albo wysłany: wpis dotrze do pliku dopiero korektą ewidencji "
            "w ciągu 14 dni (art. 109 ust. 3e ustawy o VAT). "
            + rv_nabycie.zdanie_o_korekcie_jpk(okres, wysylka_z_programu=uslugi_kpir.placi_pit_osoby_fizycznej(cfg))
        )
    return zdania


def _nieczynny_na(cfg: Konfiguracja, conn: sqlite3.Connection, dzien: date) -> bool:
    """Podatnik nieczynny w VAT (zwolniony albo niezarejestrowany) na dzień obowiązku. Status to ta sama funkcja
    co przy art. 17 i w rejestrze VAT: profil, a gdy go nie ma, zapasowy status z config.toml. `nieustalony` to
    odmowa: program nie zgaduje, czy VAT z importu się odlicza."""
    status = podatki_profil.status_vat_biezacy(cfg, conn, dzien)
    if status == "nieustalony":
        # Spółka nie ma profilu podatkowego: status na dzień idzie z kartoteki statusu VAT spółki.
        uzupelnij = (
            "Uzupełnij kartotekę statusu VAT spółki (ekran „VAT i JPK”) dla tego dnia."
            if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
            else "Uzupełnij profil podatkowy dla tego dnia."
        )
        raise NieprawidloweDaneError(
            f"Brak statusu VAT na dzień obowiązku {dzien.isoformat()}. Bez niego nie wiadomo, czy VAT z importu "
            "usługi odlicza się (art. 88 ust. 4 ustawy o VAT). " + uzupelnij,
            kod="rejestr_vat.status_vat_brak",
        )
    return status != "czynny"


def _odrzuc_odliczenie_nieczynnego(odliczenie: str | None) -> None:
    if odliczenie not in (None, "brak"):
        raise NieprawidloweDaneError(
            "Podatnik nieczynny w VAT nie odlicza VAT z importu usług (art. 88 ust. 4 ustawy o VAT), "
            "więc wybór odliczenia jest sprzeczny z przepisem. Zostaw prawo puste albo wybierz „brak”.",
            kod="rejestr_vat.import_uslug_odliczenie",
        )


def _wymagaj_zapisu_nieczynnego(conn: sqlite3.Connection, faktura_zakupu_id: int) -> None:
    """Nieczynny nie odlicza VAT z importu, więc zapisane prawo ma być „brak”. Import zapisany, gdy podatnik
    był czynny, ma wiersz rejestru z K_43 i prawo „pelne”. Program go nie usuwa ani nie wycofuje z JPK,
    więc nie udaje, że prawo zmieniono: odmowa mówi, co z wierszem zrobić. Prawo „brak” już zapisane to
    stan zgodny, nie ma czego zmieniać."""
    zapisane = conn.execute(
        "SELECT prawo_do_odliczenia_importu FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
    ).fetchone()[0]
    if zapisane == "brak":
        return
    raise NieprawidloweDaneError(
        f"Podatnik jest nieczynny w VAT na dzień obowiązku, a faktura ma zapisane prawo do odliczenia "
        f"„{zapisane or 'nie wybrane'}”. Prawo nie zmienia się po cichu: wiersz rejestru VAT tej faktury "
        "trzeba wycofać albo skorygować ręcznie, zanim prawo zostanie ustawione na „brak”.",
        kod="rejestr_vat.import_uslug_odliczenie",
    )


def _prawo_importu(
    conn: sqlite3.Connection,
    odliczenie: str | None,
    dzien: date,
    usluga_zwolniona: bool | None,
    nieczynny: bool,
    proporcja_szacunkowa: Decimal | None = None,
) -> prawo_odliczenia.Wybor:
    """Prawo, proporcja, źródło proporcji i udział importu. Usługa zwolniona nie ma VAT do odliczenia, więc wybór byłby
    zbędny i jest odmową; przy VAT wybór jest wymagany, a proporcja z art. 90 liczy się z roku
    obowiązku podatkowego. Podatnik nieczynny nie odlicza VAT wcale."""
    if usluga_zwolniona is True:
        if odliczenie is not None:
            raise NieprawidloweDaneError(
                "Usługa zwolniona u usługodawcy nie ma importu VAT, więc prawo do odliczenia jest zbędne. Usuń je.",
                kod="rejestr_vat.import_uslug_odliczenie",
            )
        return prawo_odliczenia.Wybor(None, None, None, None)
    if nieczynny:
        _odrzuc_odliczenie_nieczynnego(odliczenie)
        return prawo_odliczenia.Wybor("brak", None, None, None)
    return prawo_odliczenia.prawo_do_odliczenia(
        conn, odliczenie, dzien.year, proporcja_szacunkowa=proporcja_szacunkowa
    )


def _opcjonalna_proporcja(tekst: str | None) -> Decimal | None:
    """Proporcja szacunkowa (art. 90 ust. 8) jako ułamek, tak jak `--proporcja`; pusta to brak."""
    if tekst is None or not tekst.strip():
        return None
    return parsuj_proporcje_ulamek(tekst)


def _vat_nieodliczony_wg_prawa(podatek: Decimal, prawo: str | None, proporcja: str | None) -> Decimal:
    """VAT importu, którego nie odliczasz przy tym prawie. Ta sama reguła co
    `ZakupPozaKSeF.vat_nieodliczony_pln`: cały przy `brak`, zero przy `pelne`, reszta po proporcji."""
    if prawo == "brak":
        return podatek
    if prawo == "pelne":
        return Decimal("0")
    if prawo is None or proporcja is None:
        raise NieprawidloweDaneError(
            "Prawo do odliczenia importu nie jest wybrane, więc nie wiadomo, ile VAT wchodzi do kosztu.",
            kod="rejestr_vat.import_uslug_odliczenie",
        )
    return podatek - (podatek * Decimal(proporcja)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


_KOLUMNY_KOSZTU_KPIR: tuple[str, ...] = ("12", "13", "14", "15")


def _vat_nieodliczony_z_wierszy(
    conn: sqlite3.Connection, faktura_zakupu_id: int, wpis_id: int, kolumna: str, podatek: Decimal
) -> Decimal | None:
    """VAT nieodliczony, który przy księgowaniu wszedł do kosztu, odtworzony z wiersza KPiR i wiersza rejestru.

    Wpis sprzed zapisu `vat_nieodliczony` w dzienniku ma w kolumnie kosztu samo netto (koszt = netto, tak jak
    księgował go `kpir.model`), więc różnica kolumna minus netto to VAT w koszcie. Netto to netto z faktury, z
    kursem PIT i ewentualnym VAT obcym, tak jak przy księgowaniu. Wiersz rejestru z K_43 potwierdza wynik: VAT
    nieodliczony to podatek minus K_43. Gdy różnica wypada poza przedział 0..podatek, albo wiersze się nie
    zgadzają (np. koszt zerowy przy reprezentacji), zwraca `None`: program nie zgaduje."""
    kpir = conn.execute(
        "SELECT kol12_zakup_towarow, kol13_koszty_uboczne_zakupu, kol14_wynagrodzenia, kol15_pozostale_wydatki "
        "FROM kpir_wpis WHERE id = ?",
        (wpis_id,),
    ).fetchone()
    faktura = conn.execute(
        "SELECT netto_pln, vat_obcy_pln, vat_obcy_do_kosztow FROM faktura_zakupu WHERE id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if kpir is None or faktura is None or faktura[0] is None or kolumna not in _KOLUMNY_KOSZTU_KPIR:
        return None
    koszt_kolumny = kpir[_KOLUMNY_KOSZTU_KPIR.index(kolumna)]
    if koszt_kolumny is None:
        return None
    netto = Decimal(str(faktura[0]))
    if faktura[2]:
        netto += Decimal(str(faktura[1]))
    nieodliczony = Decimal(str(koszt_kolumny)) - netto
    if not Decimal("0") <= nieodliczony <= podatek:
        return None
    zakup = conn.execute(
        "SELECT k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura_zakupu_id,)
    ).fetchone()
    if zakup is not None and zakup[0] is not None and podatek - Decimal(str(zakup[0])) != nieodliczony:
        return None
    return nieodliczony


def _vat_zaksiegowany(
    conn: sqlite3.Connection, faktura_zakupu_id: int, podatek: Decimal, vat_podany: Decimal | None
) -> Decimal:
    """VAT nieodliczony, który jest w koszcie KPiR tej faktury: kwota zapisana przy księgowaniu
    (dziennik, `vat_nieodliczony`) minus korekty tej faktury po zmianie prawa do odliczenia.
    Faktura zaksięgowana przed tą zmianą ma 0, bo wtedy VAT nie wchodził do kosztu. Program czyta więc
    to, co faktycznie zaksięgowano, a nie to, co wynikałoby z dzisiejszego prawa do odliczenia.

    Wpis bez klucza `vat_nieodliczony` (sprzed tego zapisu) odtwarza się z wierszy KPiR i rejestru. Gdy się nie da,
    program odmawia i prosi o kwotę, a podaną przyjmuje. Podana kwota, sprzeczna z zapisem albo wierszami, to odmowa."""
    zapis = conn.execute(
        "SELECT json_extract(dane_po, '$.vat_nieodliczony'), json_extract(dane_po, '$.kpir_wpis_id'), "
        "json_extract(dane_po, '$.kolumna_kosztu') FROM dziennik_zdarzen "
        "WHERE operacja = 'ksiegowanie_faktury_zakupu' AND encja = 'kpir_wpis' "
        "AND json_extract(dane_po, '$.faktura_zakupu_id') = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if zapis is None:
        raise NieprawidloweDaneError(
            f"Brak zapisu księgowania faktury id={faktura_zakupu_id}, więc nie wiadomo, ile VAT jest w koszcie KPiR. "
            "Program tego nie zgaduje.",
            kod="kpir.brak_zapisu_vat",
        )
    if vat_podany is not None and not Decimal("0") <= vat_podany <= podatek:
        raise NieprawidloweDaneError(
            f"Podana kwota VAT w koszcie KPiR ({vat_podany} zł) jest poza zakresem od 0,00 do {podatek} zł "
            f"(VAT importu faktury id={faktura_zakupu_id}).",
            kod="kpir.vat_zaksiegowany_zly",
        )
    if zapis[0] is not None:
        wpis: Decimal | None = Decimal(str(zapis[0]))
    else:
        wpis = _vat_nieodliczony_z_wierszy(conn, faktura_zakupu_id, zapis[1], zapis[2], podatek)
    if wpis is None:
        if vat_podany is None:
            raise NieprawidloweDaneError(
                f"Wpis KPiR faktury id={faktura_zakupu_id} sprzed zapisu tej kwoty nie mówi, ile VAT nieodliczonego "
                "weszło do kosztu, a wierszy KPiR i rejestru nie da się z tym pogodzić. Podaj tę kwotę w zł, od 0,00 do "
                f"{podatek} zł: 0,00, jeśli VAT nie wszedł do kosztu, {podatek} zł, jeśli wszedł w całości. "
                "Program przyjmie podaną kwotę.",
                kod="kpir.vat_zaksiegowany_wymagany",
            )
        wpis = vat_podany
    elif vat_podany is not None and vat_podany != wpis:
        raise NieprawidloweDaneError(
            f"Podana kwota VAT w koszcie KPiR ({vat_podany} zł) nie zgadza się z zapisem księgowania faktury "
            f"id={faktura_zakupu_id} ({wpis} zł). Podaj kwotę zgodną z zapisem albo ją pomiń.",
            kod="kpir.vat_zaksiegowany_zly",
        )
    korekty = conn.execute(
        "SELECT json_extract(dane_po, '$.kwota_vat') FROM dziennik_zdarzen "
        "WHERE operacja IN ('korekta_kosztu_vat_po_utracie', 'korekta_kosztu_vat_poza_programem', "
        "'korekta_vat_bez_zmiany_kosztu') "
        "AND json_extract(dane_po, '$.faktura_zakupu_id') = ?",
        (faktura_zakupu_id,),
    ).fetchall()
    return wpis - sum((Decimal(kwota[0]) for kwota in korekty), Decimal("0"))


def _rozstrzygnij_zmiane_w_innym_okresie(okres_importu: str, biezacy: str, rodzaj: str | None) -> None:
    """Zmiana prawa po miesiącu importu: program pyta, czym jest, i nie zgaduje. Poprawa błędu idzie
    w okres importu (rejestr VAT) i w miesiąc KPiR z kosztem, zmiana przeznaczenia (art. 91 ust. 7c-7d
    ustawy o VAT) jest odmawiana, bo program nie liczy jej korekty w bieżącym okresie."""
    if rodzaj is None:
        raise NieprawidloweDaneError(
            f"Prawo do odliczenia zapisane na imporcie z {okres_importu} zmienia się w {biezacy}. Program nie "
            "zgaduje, czym to jest: poprawa błędnego wyboru (rejestr VAT w miesiącu importu, korekta KPiR w miesiącu kosztu) czy zmiana "
            "przeznaczenia (art. 91 ust. 7c-7d ustawy o VAT). Podaj `--rodzaj poprawa-bledu` albo "
            "`--rodzaj zmiana-przeznaczenia`. Nic nie zapisano.",
            kod="rejestr_vat.rodzaj_zmiany_wymagany",
        )
    if rodzaj == "zmiana_przeznaczenia":
        raise NieprawidloweDaneError(
            f"Zmiana przeznaczenia importu z {okres_importu} w {biezacy} (art. 91 ust. 7c-7d ustawy o VAT) nie jest "
            "obsługiwana: program nie liczy korekty w bieżącym okresie. Nic nie zapisano.",
            kod="rejestr_vat.zmiana_przeznaczenia_nieobslugiwana",
        )
    if rodzaj != "poprawa_bledu":
        raise NieprawidloweDaneError(
            f"Nieznany rodzaj zmiany prawa do odliczenia: {rodzaj!r}. Nic nie zapisano.",
            kod="rejestr_vat.rodzaj_zmiany_zly",
        )


def _proporcja_inna(zapisana: str | None, nowa: Decimal | None) -> bool:
    """Czy zapisana w bazie proporcja (tekst) różni się od nowej. Brak proporcji to `None` po obu stronach."""
    return (None if zapisana is None else Decimal(zapisana)) != nowa


def _wpis_kpir_faktury(
    conn: sqlite3.Connection, faktura_zakupu_id: int
) -> tuple[int, str, kpir_srodki_trwale.SamochodZakupu | None]:
    """Rok, miesiąc i limit samochodu wpisu KPiR, którym koszt faktury wszedł do księgi (wpis z dziennika księgowania).
    Okres obowiązku VAT należy do rejestru; korekta kosztu wraca do miesiąca, w którym stoi ten koszt. Limit
    samochodu to ten, który przy księgowaniu zapisano we wpisie; `None` bez samochodu albo gdy wpis go nie ma."""
    wiersz = conn.execute(
        "SELECT k.rok, k.miesiac, k.samochod_rodzaj, k.samochod_wartosc_ubezpieczenia FROM dziennik_zdarzen d "
        "JOIN kpir_wpis k ON k.id = json_extract(d.dane_po, '$.kpir_wpis_id') "
        "WHERE d.operacja = 'ksiegowanie_faktury_zakupu' AND d.encja = 'kpir_wpis' "
        "AND json_extract(d.dane_po, '$.faktura_zakupu_id') = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(
            f"Brak zapisu księgowania faktury id={faktura_zakupu_id}, więc nie wiadomo, w którym miesiącu KPiR "
            "jest koszt. Program tego nie zgaduje.",
            kod="kpir.brak_zapisu_vat",
        )
    rodzaj = wiersz[2]
    if rodzaj is None or rodzaj == kpir_srodki_trwale.RODZAJ_BEZ_LIMITU:
        samochod = None
    else:
        wartosc = None if wiersz[3] is None else Decimal(wiersz[3])
        samochod = kpir_srodki_trwale.SamochodZakupu(rodzaj=rodzaj, wartosc_ubezpieczenia=wartosc)
    return int(wiersz[0]), str(wiersz[1]), samochod


def _koszt_po_limicie(
    baza: Decimal, vat_w_koszcie: Decimal, samochod: kpir_srodki_trwale.SamochodZakupu | None, miesiac: str
) -> Decimal:
    """Koszt zakupu z VAT nieodliczonym `vat_w_koszcie` po limicie samochodu, tak jak przy księgowaniu: limit liczy się
    od netto razem z VAT nieodliczonym (`kpir.model`). Bez samochodu koszt to ich suma, a limit z miesiąca księgowania."""
    kwota = baza + vat_w_koszcie
    if samochod is None:
        return kwota
    return kpir_srodki_trwale.koszt_samochodu_zakupu(kwota, samochod, date.fromisoformat(f"{miesiac}-01"))


def _korekta_kosztu_po_zmianie(
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    prawo: str | None,
    proporcja: Decimal | None,
    *,
    vat_podany: Decimal | None,
    miesiac_zaplaty: str | None = None,
    koszt_poza_programem: bool = False,
) -> tuple[int | None, str]:
    """Zmiana prawa do odliczenia zaksięgowanego importu przelicza koszt KPiR jawnym wpisem korygującym
    (`kpir.model.zaksieguj_korekte_kosztu_vat`, ten sam mechanizm co korekta po utracie zwolnienia). Zmniejszenie
    kosztu ponad koszty miesiąca idzie do przychodu (art. 22 ust. 7d ustawy o PIT), tak jak tam.
    VAT, który przestaje być odliczony, wchodzi do kosztu; VAT, który wraca do odliczenia, z kosztu schodzi.
    Przy samochodzie z limitem (pkt 46, 46a, 47) zmiana kosztu to różnica kosztów po limicie, a nie sam VAT.
    Miesiąc korekty: przy poprawie błędu to miesiąc KPiR, w którym stoi koszt faktury (rejestr VAT zostaje
    w miesiącu obowiązku). Gdy zmianę wywoła dopisana zapłata przy metodzie kasowej (`miesiac_zaplaty`, RRRR-MM), a jest
    późniejsza niż miesiąc kosztu, korekta idzie w miesiąc zapłaty: przyczyną nie był błąd, lecz dokument
    potwierdzający zapłatę (art. 22 ust. 7c ustawy o PIT). Rok wpisu KPiR jest rokiem tego miesiąca.
    Zamknięty miesiąc korekty odmawia bez `koszt_poza_programem`, z komunikatem, że nic nie zapisano. Z tą flagą program
    nie pisze do KPiR: zapisuje w dzienniku operację `korekta_kosztu_vat_poza_programem` (kwota VAT z tym samym znakiem co
    w KPiR), a zdanie mówi, ile i za który miesiąc rozliczyć poza programem. Miesiąc otwarty idzie do KPiR bez względu na flagę.
    Gdy zmiana kosztu po limicie samochodu zaokrągla się do zera, KPiR się nie rusza: różnicę VAT zapisuje się w dzienniku
    jako `korekta_vat_bez_zmiany_kosztu`, bo to z dziennika `_vat_zaksiegowany` liczy VAT w koszcie.
    Zakup spoza KSeF bez wpisu KPiR nie ma czego korygować. Ile VAT jest w koszcie, czyta się z zapisu
    księgowania i poprzednich korekt tej faktury (`_vat_zaksiegowany`), a nie z dzisiejszego prawa.
    Zwraca parę: rok wpisu KPiR, gdy powstał (inaczej `None`), oraz zdanie o korekcie poza programem (inaczej pusty
    tekst). Pusta para, gdy nic nie trzeba było korygować."""
    wiersz = conn.execute(
        "SELECT status_ksiegowania, podatek_import_pln, numer_faktury, netto_pln, vat_obcy_pln, vat_obcy_do_kosztow "
        "FROM faktura_zakupu WHERE id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is None or wiersz[0] != "zaksiegowana" or wiersz[1] is None:
        return None, ""
    podatek = Decimal(wiersz[1])
    v_przed = _vat_zaksiegowany(conn, faktura_zakupu_id, podatek, vat_podany)
    v_po = _vat_nieodliczony_wg_prawa(podatek, prawo, None if proporcja is None else str(proporcja))
    # Dodatnia zmiana zmniejsza VAT w koszcie (VAT znów odliczony), ujemna go zwiększa (VAT przestał być odliczony).
    # Ta różnica idzie do dziennika, bo po niej liczy się VAT w koszcie.
    zmiana_vat = v_przed - v_po
    if zmiana_vat == 0:
        return None, ""
    # Środek trwały: korekta zmieniłaby jego wartość początkową, więc taką zmianę program odmawia. Zmiana zerowa
    # (np. pierwszy wybór prawa, który niczego w koszcie nie zmienia) przechodzi bez korekty.
    srodek = conn.execute(
        "SELECT srodek_trwaly FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura_zakupu_id,)
    ).fetchone()
    if srodek is not None and srodek[0]:
        raise NieprawidloweDaneError(
            f"Faktura {wiersz[2]} jest środkiem trwałym, a zmiana prawa do odliczenia po zaksięgowaniu zmienia "
            "jego wartość początkową. Program nie liczy takiej korekty: rozstrzyga ją się ręcznie.",
            kod="kpir.korekta_srodka_trwalego",
        )
    # Koszt w KPiR liczy się po limicie samochodu z wpisu pierwotnego (ten sam miesiąc co koszt), więc zmiana kosztu
    # może być mniejsza niż zmiana VAT. Bez samochodu obie są równe.
    baza = Decimal(wiersz[3]) + (Decimal(wiersz[4]) if wiersz[5] else Decimal("0"))
    rok, miesiac, samochod = _wpis_kpir_faktury(conn, faktura_zakupu_id)
    zmiana_kosztu = _koszt_po_limicie(baza, v_przed, samochod, miesiac) - _koszt_po_limicie(
        baza, v_po, samochod, miesiac
    )
    if zmiana_kosztu == 0:
        # Koszt po limicie samochodu się nie rusza, więc KPiR zostaje bez korekty. Rejestr VAT zmienia usługa odliczenia.
        dziennik.zapisz(
            conn,
            operacja="korekta_vat_bez_zmiany_kosztu",
            encja="faktura_zakupu",
            encja_id=faktura_zakupu_id,
            dane_po={
                "faktura_zakupu_id": faktura_zakupu_id,
                "kwota_vat": f"{zmiana_vat:.2f}",
                "kwota_kosztu": "0.00",
            },
        )
        return None, (
            f" Zmiana VAT o {abs(zmiana_vat):.2f} zł nie zmienia kosztu KPiR: po limicie samochodu korekta kosztu "
            "zaokrągla się do zera. Rejestr VAT zmieniony, a różnicę VAT zapisano w dzienniku."
        )
    dzis = zegar.teraz().date()
    kwota = abs(zmiana_kosztu)
    kierunek = "zmniejszenie" if zmiana_kosztu > 0 else "zwiększenie"
    if miesiac_zaplaty is not None and miesiac_zaplaty > miesiac:
        rok, miesiac = int(miesiac_zaplaty[:4]), miesiac_zaplaty
    if kpir_model.czy_miesiac_zamkniety(conn, miesiac):
        if not koszt_poza_programem:
            raise NieprawidloweDaneError(
                f"Miesiąc KPiR {miesiac} jest zamknięty, więc korekty kosztu o {kwota} zł (VAT z faktury {wiersz[2]}) "
                f"program nie wpisze. Nic nie zapisano: prawo do odliczenia się nie zmienia. Jeśli korektę rozliczysz "
                f"poza programem w KPiR za {miesiac}, powtórz polecenie z `--koszt-poza-programem` "
                "(w oknie i na stronie: zaznacz pole potwierdzenia).",
                kod="kpir.miesiac_zamkniety",
            )
        dziennik.zapisz(
            conn,
            operacja="korekta_kosztu_vat_poza_programem",
            encja="faktura_zakupu",
            encja_id=faktura_zakupu_id,
            dane_po={
                "faktura_zakupu_id": faktura_zakupu_id,
                "miesiac": miesiac,
                "kwota_vat": f"{zmiana_vat:.2f}",
                "kwota_kosztu": f"{zmiana_kosztu:.2f}",
            },
        )
        zdanie = (
            f" Korekta kosztu o {kwota} zł ({kierunek}, VAT z faktury {wiersz[2]}) nie trafiła do KPiR, bo miesiąc "
            f"{miesiac} jest zamknięty. Rozlicz ją poza programem w KPiR za {miesiac}."
        )
        return None, zdanie
    kpir_model.zaksieguj_korekte_kosztu_vat(
        conn,
        rok=rok,
        miesiac=miesiac,
        data_zdarzenia=dzis,
        kwota_vat=zmiana_vat,
        kwota_kosztu=zmiana_kosztu,
        faktura_zakupu_id=faktura_zakupu_id,
        opis=(
            f"Korekta kosztu o VAT importu usług (zmiana prawa do odliczenia), faktura {wiersz[2]}: "
            f"{kierunek} o {kwota} zł"
        ),
    )
    return rok, ""


def _polecenie_odliczenia(
    faktura_zakupu_id: int,
    odliczenie: str | None,
    rodzaj_zmiany: str | None,
    proporcja_szacunkowa: str | None,
    vat_zaksiegowany: str | None,
    koszt_poza_programem: bool,
) -> str:
    """Polecenie `rejestr-vat import-uslug-odliczenie`, które odmowa podaje do wpisania dosłownie. Niesie każdy parametr,
    który podał użytkownik, tak jak go wpisał, a datę zapłaty jako miejsce do uzupełnienia."""
    czesci = [f"--faktura {faktura_zakupu_id}"]
    if odliczenie is not None:
        czesci.append(f"--odliczenie {shlex.quote(odliczenie)}")
    if rodzaj_zmiany is not None:
        czesci.append(f"--rodzaj {rodzaj_zmiany.replace('_', '-')}")
    if proporcja_szacunkowa is not None:
        czesci.append(f"--proporcja-szacunkowa {shlex.quote(proporcja_szacunkowa)}")
    if vat_zaksiegowany is not None:
        czesci.append(f"--vat-zaksiegowany {shlex.quote(vat_zaksiegowany)}")
    if koszt_poza_programem:
        czesci.append("--koszt-poza-programem")
    czesci.append("--data-zaplaty RRRR-MM-DD")
    return "rejestr-vat import-uslug-odliczenie " + " ".join(czesci)


def _zdanie_o_wyprzedzeniu(
    conn: sqlite3.Connection, dzien: date, prawo: PrawoDoOdliczenia | None, zaplata: date
) -> str:
    """Odliczenie stoi w okresie obowiązku, a zapłata przypada w późniejszym kwartale: odliczenie wyprzedza zapłatę
    (art. 86 ust. 10e ustawy o VAT). Nie odmawia, bo zmiana nie zwiększa VAT, ale program nie przenosi wiersza, więc zdanie
    mówi, co poprawić poza programem. Pusty tekst, gdy odliczenia nie ma albo zapłata nie wyprzedza."""
    if prawo in (None, "brak") or not import_uslug.kasowy_bez_zaplaty(
        conn, prawo=prawo, dzien_obowiazku=dzien, data_zaplaty=zaplata
    ):
        return ""
    _klucz, etykieta = import_uslug.okres_rozliczeniowy(conn, dzien)
    return (
        f" Odliczenie stoi za {etykieta}, a zapłata {zaplata.isoformat()} przypada w późniejszym kwartale, więc "
        "odliczenie wyprzedza zapłatę (art. 86 ust. 10e ustawy o VAT). Program go nie przenosi: skoryguj je poza "
        f"programem w rozliczeniu za kwartał zapłaty, a jeśli JPK za {etykieta} jest już złożony, popraw go."
    )


def _kwoty_zakupu_importu(conn: sqlite3.Connection, faktura_zakupu_id: int) -> tuple[object, ...] | None:
    """Okres i K_40..K_43 wiersza zakupu importu usług; `None`, gdy wiersza rejestru jeszcze nie ma."""
    wiersz = conn.execute(
        "SELECT okres, k_40, k_41, k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    return None if wiersz is None else tuple(wiersz)


def _zdanie_o_zlozonym_jpk(
    conn: sqlite3.Connection,
    przed: tuple[object, ...] | None,
    po: tuple[object, ...] | None,
    *,
    wysylka_z_programu: bool,
) -> str:
    """Zmiana K_40..K_43 w okresie ze złożonym JPK nie dotrze do pliku bez korekty. Sama data zapłaty kwot nie zmienia,
    więc zdanie pada tylko przy zmianie kwot. Wiersz, który dopiero powstaje (`przed` None), też zmienia plik, więc zdanie
    pada także wtedy. Tekst jak przy WNT w `uslugi.towary_ue`."""
    if po is None or (przed is not None and przed[1:] == po[1:]):
        return ""
    okres = str(po[0])
    if not rv_model.jpk_blokuje_wiersz(conn, okres):
        return ""
    return (
        f" JPK za {okres} jest już złożony albo wysłany: zmiana dotrze do niego dopiero korektą ewidencji "
        "w ciągu 14 dni (art. 109 ust. 3e ustawy o VAT). "
        + rv_nabycie.zdanie_o_korekcie_jpk(okres, wysylka_z_programu=wysylka_z_programu)
    )


def ustaw_odliczenie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_zakupu_id: int,
    odliczenie: str | None,
    rodzaj_zmiany: str | None = None,
    vat_zaksiegowany: str | None = None,
    proporcja_szacunkowa: str | None = None,
    data_zaplaty: str | None = None,
    koszt_poza_programem: bool = False,
) -> str:
    """Prawo do odliczenia importu usług dla faktury zapisanej bez niego (sprzed migracji 0216)
    albo jego zmiana. Ta sama funkcja dla CLI, okna i strony (reguła 4 `AGENTS.md`).

    `koszt_poza_programem`: potwierdzenie, że korektę kosztu za zamknięty miesiąc KPiR rozliczy się poza programem.
    Bez niego zmiana w zamkniętym miesiącu to odmowa. Z nim rejestr VAT się zmienia, KPiR nie, a wynik mówi, ile i za który
    miesiąc rozliczyć. Miesiąc otwarty tej flagi nie dotyczy.

    `vat_zaksiegowany`: VAT nieodliczony, który przy księgowaniu wszedł do kosztu KPiR. Potrzebny tylko,
    gdy wpis KPiR sprzed zapisu tej kwoty nie daje się odtworzyć z wierszy; wtedy odmowa o niego prosi.

    Zmiana prawa zapisanego na imporcie w innym miesiącu niż miesiąc importu to albo poprawa błędu
    (`poprawa_bledu`: rejestr VAT w okresie importu, korekta KPiR w miesiącu kosztu), albo zmiana
    przeznaczenia z art. 91 ust. 7c-7d ustawy o VAT (`zmiana_przeznaczenia`), której program nie obsługuje. Program nie zgaduje: bez
    `rodzaj_zmiany` pyta odmową, a zmiany przeznaczenia odmawia.

    Rok do proporcji z art. 90 to rok obowiązku podatkowego. Faktura sprzed migracji 0144 go nie ma,
    więc bierze się okres jej wiersza w rejestrze VAT: miesiąc, w którym import wykazano w JPK.
    Brak obu to odmowa, bo program nie zgaduje roku.

    `data_zaplaty` (RRRR-MM-DD, pusta to brak) dopisuje albo zastępuje zapłatę faktury, jak przy WNT: inna data
    zastępuje zapisaną (stara zostaje w dzienniku). Odmowa przed każdym zapisem pada, gdy data przesuwa dzień
    obowiązku, przy wzroście odliczenia zapłata przypada w późniejszym kwartale niż dzień obowiązku, albo gdy
    podatnik jest nieczynny. Wynik to zdanie o złożonym JPK i zdanie o odliczeniu wyprzedzającym zapłatę, jeśli
    zmiana je wywołuje; pusty tekst, gdy nic takiego nie zachodzi."""
    rok_korekty: int | None = None
    uwaga = ""
    nowa_zaplata = prawo_odliczenia.data_zaplaty_nie_z_przyszlosci(import_uslug.zaplata_z_tekstu(data_zaplaty or ""))
    # Odmowa podaje to polecenie do wpisania dosłownie, więc niesie każdy parametr, który podał użytkownik.
    polecenie = _polecenie_odliczenia(
        faktura_zakupu_id, odliczenie, rodzaj_zmiany, proporcja_szacunkowa, vat_zaksiegowany, koszt_poza_programem
    )
    with operacja(conn, kontekst), transakcja(conn):
        faktura = conn.execute(
            "SELECT art17_dostawa, data_zaplaty, anulowany_powod FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
        ).fetchone()
        if faktura is not None and faktura[2] is not None:
            # Wycofany zakup nie ma prawa do odliczenia: wiersz rejestru jest oznaczony, a zakup stoi w KPiR tylko jako storno.
            if faktura[0] == 1:
                raise NieprawidloweDaneError(
                    "Dostawa z art. 17 ust. 1 pkt 5 wycofana po zapisie nie ma prawa do odliczenia do zmiany. "
                    "Wpisz ją ponownie jako nowy zakup.",
                    kod="rejestr_vat.dostawa_art17_anulowanie",
                )
            raise NieprawidloweDaneError(
                "Import usług wycofany po zapisie nie ma prawa do odliczenia do zmiany. Wpisz go ponownie jako nowy zakup.",
                kod="rejestr_vat.import_uslug_odliczenie",
            )
        # Zmiana prawa pierwotnej przy niewycofanej nocie zabrałaby jej K_43, a nota zostałaby z dawnym VAT.
        # Program nie przelicza kwot not, więc odmawia przed zapisem: najpierw wycofuje się notę.
        if faktura is not None and conn.execute(
            "SELECT 1 FROM faktura_zakupu WHERE koryguje_faktura_zakupu_id = ? AND anulowany_powod IS NULL LIMIT 1",
            (faktura_zakupu_id,),
        ).fetchone() is not None:
            raise NieprawidloweDaneError(
                f"Faktura zakupu id={faktura_zakupu_id} ma niewycofaną notę korygującą. Zmiana prawa do odliczenia "
                "pierwotnej zostawiłaby notę z dawnym VAT. Najpierw wycofaj notę, potem zmień odliczenie.",
                kod="rejestr_vat.korekta_importu_odliczenie",
            )
        if faktura is not None and faktura[0] == 1:
            # Zmiana po zapisie ruszyłaby K_43, a K_32 po stronie sprzedaży zostałaby stara.
            raise NieprawidloweDaneError(
                "Prawo do odliczenia dostawy z art. 17 ust. 1 pkt 5 wybiera się przy zapisie faktury. "
                "Po zapisie program go nie zmienia.",
                kod="rejestr_vat.import_uslug_odliczenie",
            )
        wiersz = conn.execute(
            "SELECT data_obowiazku FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,)
        ).fetchone()
        okres_wiersza = conn.execute(
            "SELECT okres FROM rejestr_vat_import_uslug WHERE faktura_zakupu_id = ? AND anulowany_powod IS NULL",
            (faktura_zakupu_id,),
        ).fetchone()
        # Zapłata dopisana przy metodzie kasowej to powstanie prawa po zapłacie, a nie poprawa błędu (jak przy WNT),
        # więc pytania o rodzaj zmiany nie ma, gdy go nie podano. Metodę sprawdza się w dniu obowiązku.
        dopisuje_zaplate = nowa_zaplata is not None and faktura is not None and faktura[1] is None
        dopisanie_kasowe = False
        if wiersz is not None and wiersz[0] is not None:
            dzien = date.fromisoformat(wiersz[0])
            rok = dzien.year
            okres_importu = wiersz[0][:7]
            dopisanie_kasowe = dopisuje_zaplate and podatki_profil.metoda_kasowa_w_dniach(conn, [dzien]) is True
            # Status VAT na dzień obowiązku: nieczynny nie odlicza, więc zapisane prawo musi być „brak”.
            if _nieczynny_na(cfg, conn, dzien):
                _odrzuc_odliczenie_nieczynnego(odliczenie)
                if nowa_zaplata is not None:
                    raise NieprawidloweDaneError(
                        "Podatnik nieczynny w VAT nie odlicza VAT z importu usług (art. 88 ust. 4 ustawy o VAT), więc data "
                        "zapłaty do odliczenia nie ma znaczenia. Usuń ją. Nic nie zapisano.",
                        kod="rejestr_vat.import_uslug_odliczenie",
                    )
                _wymagaj_zapisu_nieczynnego(conn, faktura_zakupu_id)
                return ""
        elif okres_wiersza is not None:
            rok = int(okres_wiersza[0][:4])
            okres_importu = okres_wiersza[0]
            if nowa_zaplata is not None:
                raise NieprawidloweDaneError(
                    "Faktura sprzed migracji 0144 nie ma dnia obowiązku, więc data zapłaty nie ma do czego się odnieść. "
                    "Nic nie zapisano.",
                    kod="rejestr_vat.import_uslug_odliczenie",
                )
        else:
            raise NieprawidloweDaneError(
                f"Brak faktury zakupu id={faktura_zakupu_id} z obowiązkiem podatkowym VAT.",
                kod="rejestr_vat.import_uslug_odliczenie",
            )
        prawo, proporcja, podstawa_czesciowego, udzial = prawo_odliczenia.prawo_do_odliczenia(
            conn, odliczenie, rok, proporcja_szacunkowa=_opcjonalna_proporcja(proporcja_szacunkowa)
        )
        zapisane_prawo, zapisana_proporcja = conn.execute(
            "SELECT prawo_do_odliczenia_importu, proporcja_odliczenia_importu FROM faktura_zakupu WHERE id = ?",
            (faktura_zakupu_id,),
        ).fetchone()
        biezacy = okres_miesieczny(zegar.teraz().date())
        # Ta sama kategoria przy innej proporcji (pojazd-50 z 50 % na 40 %) też zmienia K_43 w zamkniętym okresie,
        # więc pilnuje ją ten sam warunek co zmiana prawa.
        zmiana = zapisane_prawo != prawo or _proporcja_inna(zapisana_proporcja, proporcja)
        # Pytania o rodzaj nie ma tylko przy zapisanym „brak” z dopisaną zapłatą na metodzie kasowej. Przy innym prawie
        # zmiana może być poprawką błędu albo zmianą przeznaczenia, więc program pyta jak dotąd.
        bez_pytania_o_rodzaj = dopisanie_kasowe and rodzaj_zmiany is None and zapisane_prawo == "brak"
        # Zapłata dopisana na metodzie kasowej przy prawie „brak” to powstanie prawa po zapłacie: korekta KPiR idzie wtedy
        # w miesiąc zapłaty (art. 22 ust. 7c ustawy o PIT), a nie w miesiąc kosztu.
        zaplata_wywoluje_zmiane = dopisanie_kasowe and zapisane_prawo == "brak"
        if zapisane_prawo is not None and zmiana and okres_importu != biezacy and not bez_pytania_o_rodzaj:
            _rozstrzygnij_zmiane_w_innym_okresie(okres_importu, biezacy, rodzaj_zmiany)
        if nowa_zaplata is not None:
            import_uslug.sprawdz_zmiane_zaplaty(conn, faktura_zakupu_id=faktura_zakupu_id, data_zaplaty=nowa_zaplata)
        # Przed korektą KPiR: korekta idzie do księgi pierwsza, więc odmowa ma być przed nią, a nie tylko wycofana.
        if import_uslug.zwieksza_odliczenie_importu(
            conn, faktura_zakupu_id=faktura_zakupu_id, prawo=prawo, proporcja=proporcja
        ):
            import_uslug.sprawdz_kasowy_zakup_faktury(
                conn,
                faktura_zakupu_id=faktura_zakupu_id,
                prawo=prawo,
                zmiana_prawa=True,
                data_zaplaty=nowa_zaplata,
                polecenie_zmiany=polecenie,
            )
        rok_korekty, zdanie_korekty = _korekta_kosztu_po_zmianie(
            conn,
            faktura_zakupu_id,
            prawo,
            proporcja,
            vat_podany=_opcjonalna_kwota(vat_zaksiegowany),
            miesiac_zaplaty=nowa_zaplata.strftime("%Y-%m") if zaplata_wywoluje_zmiane and nowa_zaplata else None,
            koszt_poza_programem=koszt_poza_programem,
        )
        przed_kwoty = _kwoty_zakupu_importu(conn, faktura_zakupu_id)
        import_uslug.ustaw_odliczenie(
            conn,
            faktura_zakupu_id=faktura_zakupu_id,
            prawo_do_odliczenia=prawo,
            proporcja=proporcja,
            podstawa_czesciowego=podstawa_czesciowego,
            udzial_pojazdu=udzial,
            data_zaplaty=nowa_zaplata,
            polecenie_zmiany=polecenie,
        )
        uwaga = zdanie_korekty + _zdanie_o_zlozonym_jpk(
            conn,
            przed_kwoty,
            _kwoty_zakupu_importu(conn, faktura_zakupu_id),
            wysylka_z_programu=uslugi_kpir.placi_pit_osoby_fizycznej(cfg),
        )
        if nowa_zaplata is not None and wiersz is not None and wiersz[0] is not None:
            uwaga += _zdanie_o_wyprzedzeniu(conn, date.fromisoformat(wiersz[0]), prawo, nowa_zaplata)
    if rok_korekty is not None:
        # Korekta idzie do KPiR, więc plik KPiR roku korekty odwieża się po zatwierdzeniu, jak po każdym zapisie księgi.
        with operacja(conn, kontekst):
            eksportuj_po_zmianie(cfg, conn, rok_korekty)
    return uwaga


_KOD_ART17 = "rejestr_vat.zakup_towaru_art17"


def _wymagaj_czynnego_vat(cfg: Konfiguracja, conn: sqlite3.Connection, dzien: date) -> None:
    """Program prowadzi zakup z art. 17 ust. 1 pkt 5 tylko dla nabywcy czynnego (rozliczenie w rejestrze VAT).
    Ustawa nie zawęża jednak pkt 5 lit. b do czynnych: obejmuje każdego podatnika z siedzibą w kraju,
    także zwolnionego (art. 113). Taki nabywca ma podatek należny, którego program nie deklaruje, więc
    odmawia z prawdziwym powodem. Status z kartoteki na dzień obowiązku (`podatki.profil`)."""
    status = podatki_profil.status_vat_biezacy(cfg, conn, dzien)
    if status != "czynny":
        raise NieprawidloweDaneError(
            f"Nabywca ma status {status} na {dzien.isoformat()}. Art. 17 ust. 1 pkt 5 lit. b ustawy o VAT obejmuje "
            "również podatnika zwolnionego z siedzibą w kraju, więc podatek z tej dostawy jest należny i nie "
            "wynika z zakupu. Program nie prowadzi VAT-9M: rozlicz go poza programem w deklaracji VAT-9M do 25. "
            "dnia następnego miesiąca (art. 99 ust. 9 ustawy o VAT). Nie zapisuj tej dostawy jako zwykłego zakupu.",
            kod=_KOD_ART17,
        )


def _opis_vat_art17(zakup: towar_art17.ZakupTowaruArt17) -> str:
    if zakup.vat_do_odliczenia_pln is None:
        odliczenie = "bez prawa do odliczenia, K_43 pusty"
    else:
        odliczenie = f"do odliczenia {zakup.vat_do_odliczenia_pln} zł (K_43)"
    return (
        f"Dostawa towaru z art. 17 ust. 1 pkt 5 w rejestrze VAT za {zakup.data_obowiazku.strftime('%Y-%m')}: "
        f"K_31/K_32, VAT należny {zakup.podatek_pln} zł ({zakup.stawka}%), {odliczenie} "
        f"(dzień obowiązku {zakup.data_obowiazku.isoformat()})."
    )


def _dodaj_towar_art17(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    numer_faktury: str,
    nazwa_dostawcy: str,
    kraj_dostawcy: str,
    nr_vat_dostawcy: str,
    data_wystawienia: str,
    data_wykonania: str,
    data_zaplaty: str,
    waluta: str,
    kwota_netto: str,
    kwota_vat: str | None,
    kurs_nbp: str | None,
    tabela_nbp: str | None,
    kurs_vat: str | None,
    tabela_vat: str | None,
    usluga_zwolniona: bool | None,
    vat_do_kosztow: bool | None,
    opis: str | None,
    kolumna_kosztu: str,
    srodek_trwaly: bool,
    odliczenie: str | None,
    stawka_vat: str | None,
    oswiadczenie_art17: bool | None,
    zaplata_calosc: bool | None,
    proporcja_szacunkowa: str | None = None,
    adres_dostawcy: str | None = None,
    samochod: kpir_srodki_trwale.SamochodZakupu | None = None,
) -> WynikZakupuZagranicznego:
    """Dostawa towaru z art. 17 ust. 1 pkt 5 jako faktura spoza KSeF: koszt w KPiR i wpisy po obu
    stronach rejestru w jednej transakcji, tak jak przy imporcie usług. Pola usługowe (zwolnienie
    u dostawcy, obcy VAT do kosztów) są odmową, a nie cichą zmianą znaczenia."""
    rok = towar_art17.dzien_obowiazku(data_wykonania, data_zaplaty).year
    if rok >= 2027:
        # Od 1.01.2027 art. 17 ust. 1k wyłącza pkt 4 i 5 dla dostawy zwolnionej u dostawcy (art. 43 ust. 1,
        # art. 113a ust. 1 albo przepisy z art. 82 ust. 3), więc odpowiedź jest konieczna: bez niej program nie wie,
        # czy dostawa jest objęta.
        if usluga_zwolniona is None:
            raise NieprawidloweDaneError(
                "Od 1.01.2027 podaj, czy dostawca zastosował zwolnienie (art. 43 ust. 1, art. 113a ust. 1 albo przepisy "
                "wydane na podstawie art. 82 ust. 3 ustawy o VAT). Od tej odpowiedzi zależy, czy dostawa jest objęta "
                "art. 17 ust. 1 pkt 5 (ust. 1k).",
                kod=_KOD_ART17,
            )
        if usluga_zwolniona:
            raise NieprawidloweDaneError(
                "Dostawa zwolniona u dostawcy (art. 43 ust. 1, art. 113a ust. 1 albo przepisy z art. 82 ust. 3): "
                "art. 17 ust. 1 pkt 5 się "
                "nie stosuje (ust. 1k). Nie zapisuj jej jako zakupu z odwrotnym obciążeniem.",
                kod=_KOD_ART17,
            )
    elif usluga_zwolniona is not None:
        raise NieprawidloweDaneError(
            "Przed 1.01.2027 zwolnienie u dostawcy nie wyłącza art. 17 ust. 1 pkt 5 (ust. 1k jeszcze nie działa). "
            "Zostaw pole puste.",
            kod=_KOD_ART17,
        )
    if vat_do_kosztow is not None:
        raise NieprawidloweDaneError(
            "Wliczenie obcego VAT do kosztów dotyczy importu usług. Przy dostawie towaru faktura nie ma VAT, "
            "więc pole zostaw puste.",
            kod=_KOD_ART17,
        )
    prawo, proporcja, podstawa_czesciowego, udzial = prawo_odliczenia.prawo_do_odliczenia(
        conn, odliczenie, rok, proporcja_szacunkowa=_opcjonalna_proporcja(proporcja_szacunkowa)
    )
    zakup = towar_art17.przygotuj(
        numer_faktury=numer_faktury,
        nazwa_dostawcy=nazwa_dostawcy,
        kraj_dostawcy=kraj_dostawcy,
        nr_vat_dostawcy=nr_vat_dostawcy,
        data_wystawienia=data_wystawienia,
        data_dostawy=data_wykonania,
        data_zaplaty=data_zaplaty,
        zaplata_calosc=zaplata_calosc,
        waluta=waluta,
        kwota_netto=parsuj_kwote(kwota_netto),
        kwota_vat_obcego=_opcjonalna_kwota(kwota_vat) or Decimal("0"),
        stawka=stawka_vat,
        oswiadczenie=oswiadczenie_art17,
        kurs=_opcjonalna_kwota(kurs_nbp),
        tabela_nbp=tabela_nbp,
        kurs_vat=_opcjonalna_kwota(kurs_vat),
        tabela_vat=tabela_vat,
        opis=opis,
        prawo_do_odliczenia=prawo,
        proporcja_odliczenia=proporcja,
        adres_dostawcy=adres_dostawcy,
    )
    # Odmowa przed zapisem faktury, KPiR i rejestru, jak przy imporcie usług (art. 86 ust. 10e).
    import_uslug.sprawdz_kasowy_zakup(
        conn,
        prawo=zakup.prawo_do_odliczenia,
        dzien_obowiazku=zakup.data_obowiazku,
        data_zaplaty=zakup.data_zaplaty,
        pola_naleznego="K_31/K_32",
        opcja_daty=import_uslug.opcja_daty_zakupu_importu(art17=True, zmiana=False),
    )
    _wymagaj_czynnego_vat(cfg, conn, zakup.data_obowiazku)
    wymagaj_przed_zakonczeniem(cfg, conn, zakup.data_wystawienia)
    okres = zakup.data_wystawienia.strftime("%Y-%m")
    # Limit liczy się przed zapisem faktury, więc odmowa nie zostawia wiersza.
    ograniczenie, rodzaj_limitu, wartosc_limitu = uslugi_kpir.limit_kosztu_zakupu_nowego(
        leasing=None, samochod=samochod, podstawa_czesciowego=podstawa_czesciowego, miesiac=okres
    )

    with operacja(conn, kontekst):
        with transakcja(conn):
            faktura_id = towar_art17.zapisz_fakture(conn, zakup, nabywca_nip=cfg.firma_nip)
            ksiegowanie = kpir_model.zaksieguj_fakture_zakupu(
                conn,
                faktura_id,
                miesiac=okres,
                kolumna_kosztu=kolumna_kosztu,
                srodek_trwaly=srodek_trwaly,
                vat_nieodliczony=zakup.vat_nieodliczony_pln,
                ograniczenie_kosztu=ograniczenie,
                samochod_rodzaj=rodzaj_limitu,
                samochod_wartosc_ubezpieczenia=wartosc_limitu,
            )
            if ksiegowanie is None:
                raise RuntimeError(
                    "Księgowanie faktury spoza KSeF zwróciło brak wpisu — to błąd programu, "
                    "nie danych."
                )
            sprzedaz_id, zakup_id = towar_art17.zasilanie(
                conn,
                faktura_id,
                srodek_trwaly=srodek_trwaly,
                podstawa_czesciowego=podstawa_czesciowego,
                udzial_pojazdu=udzial,
            )
        lata = sorted({zakup.data_wystawienia.year, zakup.data_obowiazku.year})
        eksport = [sciezka for rok_eksportu in lata for sciezka in eksportuj_po_zmianie(cfg, conn, rok_eksportu)]

    return WynikZakupuZagranicznego(
        faktura_zakupu_id=faktura_id,
        kpir_wpis_id=ksiegowanie.wpis_id,
        rejestr_import_id=sprzedaz_id,
        rejestr_zakup_id=zakup_id,
        okres=okres,
        okres_vat=zakup.data_obowiazku.strftime("%Y-%m"),
        pola_jpk="K_31/K_32",
        netto_pln=zakup.netto_pln,
        koszt_pln=ksiegowanie.koszt_w_kpir,
        podatek_import_pln=zakup.podatek_pln,
        eksport=eksport,
        opis_kosztu=opis_kosztu_zakupu(ksiegowanie),
        opis_vat=_opis_vat_art17(zakup) + _zdanie_o_zlozonym_okresie_zakupu(cfg, conn, zakup.data_obowiazku.strftime("%Y-%m")),
    )


def uzupelnij_adres_dostawcy(
    conn: sqlite3.Connection, *, kontekst: Kontekst, faktura_id: int, adres: str
) -> None:
    """Zapisuje adres dostawcy (K_5B w JPK_PKPiR) fakturze spoza KSeF, która go nie ma.

    Program nie zgaduje adresu: JPK_PKPiR odmawia wiersza bez niego i wskazuje tę funkcję. Faktura z KSeF
    nie jest tu celem, bo jej adres kontrahenta nie wpisuje się ręcznie. Odmowy: `rejestr_vat.zakup_poza_ksef`."""
    adres_n = (adres or "").strip()
    if not adres_n:
        raise NieprawidloweDaneError(
            "Podaj adres dostawcy: ulicę, kod i miejscowość (K_5B).", kod="rejestr_vat.zakup_poza_ksef"
        )
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT zrodlo, sprzedawca_adres FROM faktura_zakupu WHERE id = ?", (faktura_id,)
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(f"Brak faktury zakupu id={faktura_id}.", kod="rejestr_vat.zakup_poza_ksef")
        if wiersz[0] != "poza_ksef":
            raise NieprawidloweDaneError(
                f"Faktura zakupu id={faktura_id} pochodzi z KSeF, a adres takiej faktury nie wpisuje się ręcznie.",
                kod="rejestr_vat.zakup_poza_ksef",
            )
        # Adres już zapisany jest faktem z dokumentu. Nadpisanie go cicho zmieniłoby to, co JPK wykazuje.
        if wiersz[1] is not None and str(wiersz[1]).strip():
            raise NieprawidloweDaneError(
                f"Faktura zakupu id={faktura_id} ma już adres dostawcy. Ta usługa uzupełnia tylko brakujący adres.",
                kod="rejestr_vat.adres_dostawcy_jest",
            )
        conn.execute("UPDATE faktura_zakupu SET sprzedawca_adres = ? WHERE id = ?", (adres_n, faktura_id))


def dodaj_i_zaksieguj_zakup_zagraniczny(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    numer_faktury: str,
    nazwa_dostawcy: str,
    kraj_dostawcy: str,
    nr_vat_dostawcy: str,
    data_wystawienia: str,
    data_wykonania: str,
    data_zaplaty: str,
    waluta: str,
    kwota_netto: str,
    kwota_vat: str | None = None,
    kurs_nbp: str | None = None,
    tabela_nbp: str | None = None,
    kurs_vat: str | None = None,
    tabela_vat: str | None = None,
    proporcja_szacunkowa: str | None = None,
    usluga_zwolniona: bool | None = None,
    vat_do_kosztow: bool | None = None,
    opis: str | None = None,
    kolumna_kosztu: str | None = None,
    srodek_trwaly: bool = False,
    odliczenie: str | None = None,
    towar_art17: bool = False,
    stawka_vat: str | None = None,
    oswiadczenie_art17: bool | None = None,
    zaplata_calosc: bool | None = None,
    adres_dostawcy: str | None = None,
    potwierdzam_art_28b: bool = False,
    samochod: kpir_srodki_trwale.SamochodZakupu | None = None,
) -> WynikZakupuZagranicznego:
    """Dodaje fakturę zakupu spoza KSeF i księguje ją (KPiR + rejestr VAT).

    `towar_art17=True`: dostawa towaru od podatnika bez siedziby w Polsce, dla której nabywca
    rozlicza VAT (art. 17 ust. 1 pkt 5). Wtedy `stawka_vat` (23, 8 albo 5) i `oswiadczenie_art17`
    (`True` po złożeniu oświadczenia dostawcy) są wymagane, `usluga_zwolniona` i `vat_do_kosztow`
    zostają puste, a `kwota_vat` to 0 albo puste. `data_zaplaty` może być pusta, gdy faktura jeszcze
    nie jest zapłacona: obowiązek wtedy przypada w dniu dostawy towaru albo wykonania usługi (art. 19a ust. 1).
    Zapłata za towar przed dniem dostawy wymaga `zaplata_calosc=True` (zapłacono całą fakturę, art. 19a ust. 8):
    obowiązek przypada wtedy w dniu zapłaty.

    Kwoty i kursy przychodzą jako napisy z formularza (przecinek albo kropka);
    `core.kwoty.parsuj_kwote` jest jedynym parserem, więc okno, strona i CLI
    czytają je tak samo. `kwota_netto` to netto z faktury w jej walucie,
    `kwota_vat` — polski VAT wykazany przez zagranicznego sprzedawcę (puste
    albo 0, gdy go nie ma), `vat_do_kosztow` — wybór użytkownika co do
    wliczenia tego VAT do kosztów PIT (wymagany, gdy VAT większy od zera).

    Dwa kursy: `kurs_nbp` to kurs kosztu PIT z dnia roboczego przed datą
    wystawienia (KPiR). `kurs_vat` to kurs VAT z dnia roboczego przed dniem
    obowiązku podatkowego (wcześniejsza z dat `data_wykonania` i `data_zaplaty`).
    Miesiąc KPiR wynika z daty wystawienia, okres VAT z dnia obowiązku.
    `usluga_zwolniona`: od 1.01.2027 obowiązkowe (art. 17 ust. 1k), wcześniej
    musi być puste. `odliczenie`: prawo do odliczenia VAT z importu (`pelne`,
    `pojazd-50`, `proporcja-art90`, `brak`); wymagane, gdy import ma VAT, i zbędne
    przy usłudze zwolnionej. `stawka_vat`: stawka importu usługi (`23`, `8` albo `5`);
    wymagana, gdy import ma VAT, i nie ma domyślnej (program nie zgaduje stawki).
    `potwierdzam_art_28b`: nabywca potwierdza, że usługa ma miejsce świadczenia w Polsce (art. 28b);
    bez tego potwierdzenia to odmowa, bo usługa o innym miejscu świadczenia nie jest importem w Polsce.
    Wpis `BRAK` w polu numeru to wybór użytkownika dla usługodawcy bez numeru VAT UE: wiersz idzie do K_27/K_28.

    Odmowy: `rejestr_vat.zakup_poza_ksef` (dane faktury),
    `rejestr_vat.import_uslug_odliczenie` (prawo do odliczenia),
    `KpirError` (kody `kpir.miesiac_zamkniety`, `kpir.remanent_wymagany`),
    `NieprawidloweDaneError` (kod `kwoty.nieprawidlowa_kwota`), `KonfiguracjaError`."""
    wymagaj_ksiege_podatkowej(cfg)
    # JPK_PKPiR (K_5A, K_5B) bierze nazwę i adres kontrahenta zagranicznego z faktury zakupu.
    # Adresu nie zgaduje się z numeru VAT, więc brak adresu to odmowa przed zapisem. Faktury
    # zapisane bez adresu uzupełnia `uzupelnij_adres_dostawcy`.
    if kraj_dostawcy.strip().upper() != "PL" and not (adres_dostawcy or "").strip():
        raise NieprawidloweDaneError(
            f"Dostawca z kraju {kraj_dostawcy.strip().upper()!r} wymaga adresu (K_5B w JPK_PKPiR). "
            "Podaj adres dostawcy, np. `--adres-dostawcy`.",
            kod="zakup_zagraniczny.brak_adresu_dostawcy",
        )
    # Data zapłaty z przyszłości odmawia przed zapisem tym samym kodem i zdaniem co WNT, bo metoda kasowa
    # odliczyłaby VAT przed zapłatą. Dotyczy importu usług i dostawy z art. 17, które idą tą samą drogą.
    prawo_odliczenia.data_zaplaty_nie_z_przyszlosci(import_uslug.zaplata_z_tekstu(data_zaplaty))
    if towar_art17:
        # Dostawa towaru nie ma domyślnej kolumny: 15 by zgadywało, gdzie kończy się koszt. Odmowa przed zapisem.
        if kolumna_kosztu is None:
            raise NieprawidloweDaneError(
                "Dostawa towaru z art. 17 ust. 1 pkt 5 wymaga wyboru kolumny kosztu KPiR (12, 13, 14 albo 15). "
                "Program nie zgaduje kolumny. Nic nie zapisano.",
                kod=_KOD_ART17,
            )
        return _dodaj_towar_art17(
            cfg,
            conn,
            kontekst=kontekst,
            numer_faktury=numer_faktury,
            nazwa_dostawcy=nazwa_dostawcy,
            kraj_dostawcy=kraj_dostawcy,
            nr_vat_dostawcy=nr_vat_dostawcy,
            data_wystawienia=data_wystawienia,
            data_wykonania=data_wykonania,
            data_zaplaty=data_zaplaty,
            waluta=waluta,
            kwota_netto=kwota_netto,
            kwota_vat=kwota_vat,
            kurs_nbp=kurs_nbp,
            tabela_nbp=tabela_nbp,
            kurs_vat=kurs_vat,
            tabela_vat=tabela_vat,
            usluga_zwolniona=usluga_zwolniona,
            vat_do_kosztow=vat_do_kosztow,
            opis=opis,
            kolumna_kosztu=kolumna_kosztu,
            srodek_trwaly=srodek_trwaly,
            odliczenie=odliczenie,
            stawka_vat=stawka_vat,
            oswiadczenie_art17=oswiadczenie_art17,
            zaplata_calosc=zaplata_calosc,
            proporcja_szacunkowa=proporcja_szacunkowa,
            adres_dostawcy=adres_dostawcy,
            samochod=samochod,
        )
    # Import usług bez wybranej kolumny idzie do pozostałych wydatków (15), jak dotychczas.
    kolumna_kosztu = "15" if kolumna_kosztu is None else kolumna_kosztu
    netto = parsuj_kwote(kwota_netto)
    vat = _opcjonalna_kwota(kwota_vat) or Decimal("0")
    kurs = _opcjonalna_kwota(kurs_nbp)
    kurs_v = _opcjonalna_kwota(kurs_vat)
    dzien = dzien_obowiazku(data_wykonania, data_wystawienia, data_zaplaty)
    nieczynny = usluga_zwolniona is not True and _nieczynny_na(cfg, conn, dzien)
    prawo, proporcja, podstawa_czesciowego, udzial = _prawo_importu(
        conn,
        odliczenie,
        dzien,
        usluga_zwolniona,
        nieczynny,
        _opcjonalna_proporcja(proporcja_szacunkowa),
    )

    zakup = import_uslug.przygotuj(
        numer_faktury=numer_faktury,
        nazwa_dostawcy=nazwa_dostawcy,
        kraj_dostawcy=kraj_dostawcy,
        nr_vat_dostawcy=nr_vat_dostawcy,
        adres_dostawcy=adres_dostawcy,
        data_wystawienia=data_wystawienia,
        data_wykonania=data_wykonania,
        data_zaplaty=data_zaplaty,
        waluta=waluta,
        kwota_netto=netto,
        kwota_vat_obcego=vat,
        kurs=kurs,
        tabela_nbp=tabela_nbp,
        kurs_vat=kurs_v,
        tabela_vat=tabela_vat,
        usluga_zwolniona=usluga_zwolniona,
        vat_obcy_do_kosztow=vat_do_kosztow,
        opis=opis,
        prawo_do_odliczenia=prawo,
        proporcja_odliczenia=proporcja,
        stawka=stawka_vat,
        potwierdzenie_art_28b=potwierdzam_art_28b,
    )
    # Odmowa przed jakimkolwiek zapisem: bez faktury, KPiR, rejestru i pliku (art. 86 ust. 10e).
    import_uslug.sprawdz_kasowy_zakup(
        conn,
        prawo=zakup.prawo_do_odliczenia,
        dzien_obowiazku=zakup.data_obowiazku,
        data_zaplaty=zakup.data_zaplaty,
        pola_naleznego="K_29/K_30" if zakup.dostawca.z_ue else "K_27/K_28",
        opcja_daty=import_uslug.opcja_daty_zakupu_importu(art17=False, zmiana=False),
    )
    wymagaj_przed_zakonczeniem(cfg, conn, zakup.data_wystawienia)
    okres = zakup.data_wystawienia.strftime("%Y-%m")
    # Limit liczy się przed zapisem faktury, więc odmowa nie zostawia wiersza.
    ograniczenie, rodzaj_limitu, wartosc_limitu = uslugi_kpir.limit_kosztu_zakupu_nowego(
        leasing=None, samochod=samochod, podstawa_czesciowego=podstawa_czesciowego, miesiac=okres
    )

    with operacja(conn, kontekst):
        with transakcja(conn):
            faktura_id = import_uslug.zapisz_fakture(conn, zakup, nabywca_nip=cfg.firma_nip)
            ksiegowanie = kpir_model.zaksieguj_fakture_zakupu(
                conn,
                faktura_id,
                miesiac=okres,
                kolumna_kosztu=kolumna_kosztu,
                srodek_trwaly=srodek_trwaly,
                vat_nieodliczony=zakup.vat_nieodliczony_pln,
                ograniczenie_kosztu=ograniczenie,
                samochod_rodzaj=rodzaj_limitu,
                samochod_wartosc_ubezpieczenia=wartosc_limitu,
            )
            if ksiegowanie is None:
                raise RuntimeError(
                    "Księgowanie faktury spoza KSeF zwróciło brak wpisu — to błąd programu, "
                    "nie danych."
                )
            # Nieczynny nie ma wiersza rejestru VAT: jego VAT idzie w VAT-9M, a nie w JPK_V7M.
            if nieczynny:
                rejestr_import_id, rejestr_zakup_id = None, None
            else:
                rejestr_import_id, rejestr_zakup_id = import_uslug.zasilanie_import_uslug(
                    conn,
                    faktura_id,
                    srodek_trwaly=srodek_trwaly,
                    podstawa_czesciowego=podstawa_czesciowego,
                    udzial_pojazdu=udzial,
                )
            # Bez wiersza rejestru (nieczynny, usługa zwolniona u usługodawcy) flagę środka trzyma faktura,
            # bo skrzynka i przyjęcie czytają ją stamtąd. Bez tego zapisu środek ginął po cichu.
            if rejestr_zakup_id is None:
                conn.execute(
                    "UPDATE faktura_zakupu SET srodek_trwaly_bez_rejestru = ? WHERE id = ?",
                    (1 if srodek_trwaly else 0, faktura_id),
                )
        # Eksport obejmuje rok wystawienia (KPiR) i rok obowiązku (VAT), gdy różnią się.
        lata = sorted({zakup.data_wystawienia.year, zakup.data_obowiazku.year})
        eksport = [sciezka for rok in lata for sciezka in eksportuj_po_zmianie(cfg, conn, rok)]

    pola_jpk: str | None = None
    if zakup.ma_import_vat and not nieczynny:
        pola_jpk = "K_29/K_30" if zakup.dostawca.z_ue else "K_27/K_28"
    vat_9m = zakup.podatek_import_pln if nieczynny and zakup.ma_import_vat else None
    return WynikZakupuZagranicznego(
        faktura_zakupu_id=faktura_id,
        kpir_wpis_id=ksiegowanie.wpis_id,
        rejestr_import_id=rejestr_import_id,
        rejestr_zakup_id=rejestr_zakup_id,
        okres=okres,
        okres_vat=zakup.data_obowiazku.strftime("%Y-%m") if zakup.ma_import_vat else None,
        pola_jpk=pola_jpk,
        netto_pln=zakup.netto_pln,
        koszt_pln=zakup.koszt_pln,
        podatek_import_pln=zakup.podatek_import_pln,
        eksport=eksport,
        opis_kosztu=opis_kosztu_zakupu(ksiegowanie),
        opis_vat=_opis_vat(zakup, pola_jpk, zakup.podatek_import_pln, nieczynny=nieczynny)
        + ("" if nieczynny else _zdanie_o_zlozonym_okresie_zakupu(cfg, conn, zakup.data_obowiazku.strftime("%Y-%m"))),
        vat_9m_pln=vat_9m,
        termin_vat_9m=_termin_vat_9m(zakup.data_obowiazku) if vat_9m is not None else None,
    )


@dataclass(frozen=True)
class WynikKorektyImportuUslug:
    """Nota korygująca import usług spoza KSeF: wiersz noty, wpis KPiR i zdanie o JPK."""

    faktura_zakupu_id: int
    pierwotna_faktura_zakupu_id: int
    kpir_wpis_id: int
    miesiac_kpir: str
    okres_vat: str
    netto_pln: Decimal
    podatek_pln: Decimal
    uwaga_jpk: str
    #: Zdanie o koszcie w KPiR, z korektą kosztu za miesiąc zakupu (`opis_kosztu_zakupu`), dla okna, strony i CLI.
    koszt_opis: str = ""


_GROSZ = Decimal("0.01")

#: Kolumny faktury zakupu, które nota dostaje z pierwotnej albo wylicza. Kolejność bez znaczenia dla bazy.
_KOLUMNY_NOTY: tuple[str, ...] = (
    "nr_ksef", "numer_faktury", "sprzedawca_nip", "sprzedawca_nazwa", "nabywca_nip",
    "data_wystawienia", "data_przyjecia_ksef", "data_nadania_numeru", "data_trwalego_zapisu",
    "netto", "vat", "brutto", "waluta", "sciezka_xml", "zrodlo", "kraj_dostawcy", "dostawca_nr_vat",
    "kurs_nbp", "tabela_nbp", "data_zaplaty", "netto_pln", "vat_obcy_pln", "vat_obcy_do_kosztow",
    "podatek_import_pln", "data_wykonania", "data_obowiazku", "kurs_vat", "tabela_vat", "netto_vat_pln",
    "usluga_zwolniona", "prawo_do_odliczenia_importu", "proporcja_odliczenia_importu", "sprzedawca_adres",
    "reprezentacja", "koryguje_faktura_zakupu_id",
)

#: Kwoty faktury, które nota sumuje z poprzednimi notami tego samego importu (w walucie i w złotych).
_KWOTY_NOT: tuple[str, ...] = ("netto", "vat", "netto_pln", "vat_obcy_pln", "netto_vat_pln", "podatek_import_pln")


def _grosz(kwota: Decimal) -> Decimal:
    return kwota.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _dec_lub_jeden(wartosc: object) -> Decimal:
    """Kurs bez wartości oznacza złote (faktura w PLN nie ma kursu)."""
    return Decimal("1") if wartosc is None else Decimal(str(wartosc))


def _jeden(conn: sqlite3.Connection, sql: str, parametry: tuple[object, ...]) -> sqlite3.Row | None:
    """Pierwszy wiersz z nazwami kolumn. Ustawia `row_factory` na kursorze, nie na połączeniu wołającego."""
    kursor = conn.cursor()
    kursor.row_factory = sqlite3.Row
    wiersz: sqlite3.Row | None = kursor.execute(sql, parametry).fetchone()
    return wiersz


def _wiersze(conn: sqlite3.Connection, sql: str, parametry: tuple[object, ...]) -> list[sqlite3.Row]:
    kursor = conn.cursor()
    kursor.row_factory = sqlite3.Row
    return kursor.execute(sql, parametry).fetchall()


def _slad_ksiegowania(conn: sqlite3.Connection, faktura_zakupu_id: int) -> sqlite3.Row | None:
    """Wpis KPiR faktury pierwotnej z dziennika: kolumna kosztu, miesiąc i limit samochodu (z wpisu KPiR)."""
    return _jeden(
        conn,
        "SELECT json_extract(d.dane_po, '$.kolumna_kosztu') AS kolumna, k.id AS wpis_id, k.rok AS rok, "
        "k.miesiac AS miesiac, k.samochod_rodzaj AS samochod_rodzaj "
        "FROM dziennik_zdarzen d JOIN kpir_wpis k ON k.id = json_extract(d.dane_po, '$.kpir_wpis_id') "
        "WHERE d.operacja = 'ksiegowanie_faktury_zakupu' AND d.encja = 'kpir_wpis' "
        "AND json_extract(d.dane_po, '$.faktura_zakupu_id') = ?",
        (faktura_zakupu_id,),
    )


def dodaj_korekte_importu_uslug(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    faktura_zakupu_id: int,
    numer: str,
    data_wystawienia: date,
    data_otrzymania: date,
    data_przyczyny: date,
    przyczyna_korekty: str,
    kwota_netto_roznicy: Decimal | str,
) -> WynikKorektyImportuUslug:
    """Nota korygująca import usług spoza KSeF, o ujemnej różnicy netto w walucie faktury.

    Nota to osobny dokument: własny wiersz `faktura_zakupu` z ujemnym netto i podatkiem, wskazujący fakturę pierwotną
    (`koryguje_faktura_zakupu_id`). Pierwotnej faktury i jej wierszy nie zmienia, a nowego kursu nie pobiera.
    Kurs, tabela, prawo do odliczenia, proporcja, podstawa częściowego i udział pojazdu idą z pierwotnej. Stawka
    wynika z pierwotnej: podatek noty to jej podstawa VAT razy podatek i podstawa pierwotnej. Nota domykająca
    pierwotną do zera bierze resztę groszy z sum.

    Miesiąc KPiR to miesiąc otrzymania noty, a przy `blad_rachunkowy` miesiąc kosztu pierwotnej (gdy ten miesiąc jest
    zamknięty, wpis idzie w miesiącu otrzymania, jak przy korekcie z KSeF). Okres VAT wynika z `data_przyczyny`.

    Odmowy przed pierwszym zapisem: pierwotna nie jest importem usług spoza KSeF, pierwotna jest notą, różnica nie jest
    ujemna, suma not przekroczyłaby netto pierwotnej, pierwotna jest środkiem trwałym, pierwotną objął limit kosztu
    samochodu, nie ma śladu księgowania albo kolumny kosztu, miesiąc KPiR jest zamknięty, a numer noty już istnieje.
    Zwraca wynik z zdaniem o JPK jak przy zakupie zagranicznym.
    """
    roznica = Decimal(str(kwota_netto_roznicy))
    if przyczyna_korekty not in kpir_model.PRZYCZYNY_KOREKTY_ZAKUPU:
        raise NieprawidloweDaneError(
            f"Nieznana przyczyna korekty {przyczyna_korekty!r}: dopuszczone "
            f"{', '.join(kpir_model.PRZYCZYNY_KOREKTY_ZAKUPU)}.",
            kod="rejestr_vat.korekta_importu_przyczyna",
        )
    with operacja(conn, kontekst):
        with transakcja(conn):
            pierwotna = _jeden(conn, "SELECT * FROM faktura_zakupu WHERE id = ?", (faktura_zakupu_id,))
            if pierwotna is None:
                raise NieprawidloweDaneError(
                    f"Brak faktury zakupu id={faktura_zakupu_id}.", kod="rejestr_vat.korekta_importu_brak"
                )
            zakup = _jeden(conn, "SELECT * FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura_zakupu_id,))
            import_wiersz = _jeden(
                conn,
                "SELECT anulowany_powod FROM rejestr_vat_import_uslug WHERE faktura_zakupu_id = ?",
                (faktura_zakupu_id,),
            )
            # Wycofany import ma znacznik `anulowany_powod` na wierszu rejestru. Storno KPiR sprawdzamy jako drugi sygnał.
            wycofany_import = import_wiersz is not None and import_wiersz["anulowany_powod"] is not None
            storno = _jeden(
                conn, "SELECT id FROM kpir_wpis WHERE storno_faktury_zakupu_id = ?", (faktura_zakupu_id,)
            )
            if wycofany_import or storno is not None:
                raise NieprawidloweDaneError(
                    f"Import usług id={faktura_zakupu_id} jest wycofany: nie ma czego korygować notą.",
                    kod="rejestr_vat.korekta_importu_wycofana",
                )
            if pierwotna["zrodlo"] != "poza_ksef" or import_wiersz is None or zakup is None:
                raise NieprawidloweDaneError(
                    f"Faktura zakupu id={faktura_zakupu_id} nie jest importem usług spoza KSeF (albo usługa jest "
                    "zwolniona u usługodawcy), więc nie ma czego korygować notą.",
                    kod="rejestr_vat.korekta_importu_nie_import",
                )
            # Literówka w dacie noty ustawia ją w innym miesiącu niż import (np. rok 2025 zamiast 2026): nota trafiłaby
            # do rejestru przed powstaniem importu albo otrzymana przed wystawieniem. Odmowa przed zapisem.
            obowiazek_pierwotnej = pierwotna["data_obowiazku"]
            if obowiazek_pierwotnej and data_przyczyny < date.fromisoformat(obowiazek_pierwotnej):
                raise NieprawidloweDaneError(
                    f"Data przyczyny {data_przyczyny.isoformat()} jest przed obowiązkiem podatkowym importu "
                    f"({obowiazek_pierwotnej}). Popraw datę przyczyny; nic nie zapisano.",
                    kod="rejestr_vat.korekta_importu_data",
                )
            if data_otrzymania < data_wystawienia:
                raise NieprawidloweDaneError(
                    f"Data otrzymania {data_otrzymania.isoformat()} jest przed datą wystawienia noty "
                    f"({data_wystawienia.isoformat()}). Popraw daty; nic nie zapisano.",
                    kod="rejestr_vat.korekta_importu_data",
                )
            if pierwotna["koryguje_faktura_zakupu_id"] is not None:
                raise NieprawidloweDaneError(
                    "Notę wystawia się do faktury pierwotnej, nie do innej noty.", kod="rejestr_vat.korekta_importu_nota"
                )
            if roznica >= 0:
                raise NieprawidloweDaneError(
                    "Różnica netto noty musi być ujemna: nota zmniejsza import.",
                    kod="rejestr_vat.korekta_importu_dodatnia",
                )
            if zakup["srodek_trwaly"]:
                raise NieprawidloweDaneError(
                    "Pierwotna faktura jest środkiem trwałym: nota wymaga osobnego ujęcia, którego program nie robi.",
                    kod="rejestr_vat.korekta_importu_srodek",
                )

            # Wycofana nota nie wchodzi do sumy: jej kwoty już nie są w rejestrze ani w JPK.
            noty = _wiersze(
                conn,
                "SELECT * FROM faktura_zakupu WHERE koryguje_faktura_zakupu_id = ? AND anulowany_powod IS NULL ORDER BY id",
                (faktura_zakupu_id,),
            )
            suma = {pole: sum((Decimal(str(n[pole])) for n in noty), Decimal("0")) for pole in _KWOTY_NOT}
            zostalo_netto = Decimal(pierwotna["netto"]) + suma["netto"]
            if -roznica > zostalo_netto:
                raise NieprawidloweDaneError(
                    f"Suma not przekroczyłaby netto faktury pierwotnej: zostało {zostalo_netto} zł, nota zmniejsza o "
                    f"{-roznica} zł.",
                    kod="rejestr_vat.korekta_importu_przekroczenie",
                )
            domyka = -roznica == zostalo_netto

            slad = _slad_ksiegowania(conn, faktura_zakupu_id)
            if slad is None or slad["kolumna"] is None:
                raise NieprawidloweDaneError(
                    f"Brak zapisu księgowania faktury id={faktura_zakupu_id} z kolumną kosztu, więc nie wiadomo, "
                    "gdzie w KPiR jest koszt. Program tego nie zgaduje.",
                    kod="kpir.brak_zapisu_vat",
                )
            if slad["samochod_rodzaj"] not in (None, kpir_model.SAMOCHOD_BEZ_LIMITU):
                raise NieprawidloweDaneError(
                    "Pierwotną objął limit kosztu samochodu (leasing albo ograniczenie). Nota dostałaby ten sam ułamek, "
                    "a program tego nie liczy dla noty.",
                    kod="rejestr_vat.korekta_importu_limit",
                )
            podstawa_vat = Decimal(pierwotna["netto_vat_pln"])
            if podstawa_vat == 0:
                raise NieprawidloweDaneError(
                    "Faktura pierwotna ma zerową podstawę VAT importu, więc nie da się wyliczyć stawki noty.",
                    kod="rejestr_vat.korekta_importu_podstawa",
                )

            kurs_nbp = _dec_lub_jeden(pierwotna["kurs_nbp"])
            kurs_vat = _dec_lub_jeden(pierwotna["kurs_vat"])
            vat_pierwotnej = Decimal(pierwotna["vat"])
            podatek_pierwotnej = Decimal(pierwotna["podatek_import_pln"])

            if domyka:
                vat_waluta = -(vat_pierwotnej + suma["vat"])
                netto_pln = -(Decimal(pierwotna["netto_pln"]) + suma["netto_pln"])
                vat_obcy_pln = -(Decimal(pierwotna["vat_obcy_pln"]) + suma["vat_obcy_pln"])
                netto_vat_pln = -(podstawa_vat + suma["netto_vat_pln"])
                podatek = -(podatek_pierwotnej + suma["podatek_import_pln"])
            else:
                vat_waluta = _grosz(roznica * vat_pierwotnej / Decimal(pierwotna["netto"]))
                netto_pln = _grosz(roznica * kurs_nbp)
                vat_obcy_pln = _grosz(vat_waluta * kurs_nbp)
                netto_vat_pln = _grosz(roznica * kurs_vat)
                podatek = _grosz(netto_vat_pln * podatek_pierwotnej / podstawa_vat)

            miesiac_otrzymania = data_otrzymania.strftime("%Y-%m")
            if przyczyna_korekty == "blad_rachunkowy":
                if kpir_model.czy_miesiac_zamkniety(conn, slad["miesiac"]):
                    miesiac_wpisu, zamkniety_pierwotny = miesiac_otrzymania, slad["miesiac"]
                else:
                    miesiac_wpisu, zamkniety_pierwotny = slad["miesiac"], None
                korekta_bledu = True
            else:
                miesiac_wpisu, zamkniety_pierwotny, korekta_bledu = miesiac_otrzymania, None, False
            kpir_model.wymagaj_miesiac_otwarty(conn, miesiac_wpisu)

            nr_ksef = f"{pierwotna['nr_ksef']}-KOR-{numer}"
            if _jeden(conn, "SELECT id FROM faktura_zakupu WHERE nr_ksef = ?", (nr_ksef,)) is not None:
                raise NieprawidloweDaneError(
                    f"Nota o numerze {numer} do faktury id={faktura_zakupu_id} jest już w programie. Drugi raz jej nie dodaję.",
                    kod="rejestr_vat.korekta_importu_duplikat",
                )

            okres_vat = data_przyczyny.strftime("%Y-%m")
            wartosci: dict[str, object] = {
                "nr_ksef": nr_ksef,
                "numer_faktury": numer,
                "sprzedawca_nip": None,
                "sprzedawca_nazwa": pierwotna["sprzedawca_nazwa"],
                "nabywca_nip": pierwotna["nabywca_nip"],
                "data_wystawienia": data_wystawienia.isoformat(),
                "data_przyjecia_ksef": data_otrzymania.isoformat(),
                "data_nadania_numeru": data_wystawienia.isoformat(),
                "data_trwalego_zapisu": data_wystawienia.isoformat(),
                "netto": str(roznica),
                "vat": str(vat_waluta),
                "brutto": str(roznica + vat_waluta),
                "waluta": pierwotna["waluta"],
                "sciezka_xml": "",
                "zrodlo": "poza_ksef",
                "kraj_dostawcy": pierwotna["kraj_dostawcy"],
                "dostawca_nr_vat": pierwotna["dostawca_nr_vat"],
                "kurs_nbp": pierwotna["kurs_nbp"],
                "tabela_nbp": pierwotna["tabela_nbp"],
                "data_zaplaty": pierwotna["data_zaplaty"],
                "netto_pln": str(netto_pln),
                "vat_obcy_pln": str(vat_obcy_pln),
                "vat_obcy_do_kosztow": pierwotna["vat_obcy_do_kosztow"],
                "podatek_import_pln": str(podatek),
                "data_wykonania": data_przyczyny.isoformat(),
                "data_obowiazku": data_przyczyny.isoformat(),
                "kurs_vat": pierwotna["kurs_vat"],
                "tabela_vat": pierwotna["tabela_vat"],
                "netto_vat_pln": str(netto_vat_pln),
                "usluga_zwolniona": pierwotna["usluga_zwolniona"],
                "prawo_do_odliczenia_importu": pierwotna["prawo_do_odliczenia_importu"],
                "proporcja_odliczenia_importu": pierwotna["proporcja_odliczenia_importu"],
                "sprzedawca_adres": pierwotna["sprzedawca_adres"],
                "reprezentacja": pierwotna["reprezentacja"],
                "koryguje_faktura_zakupu_id": faktura_zakupu_id,
            }
            kolumny = ", ".join(_KOLUMNY_NOTY)
            znaki = ", ".join("?" for _ in _KOLUMNY_NOTY)
            cur = conn.execute(
                f"INSERT INTO faktura_zakupu ({kolumny}) VALUES ({znaki})",
                tuple(wartosci[k] for k in _KOLUMNY_NOTY),
            )
            nota_id = wymagany_lastrowid(cur)

            _, rejestr_zakup_id = import_uslug.zasilanie_import_uslug(
                conn,
                nota_id,
                srodek_trwaly=False,
                podstawa_czesciowego=zakup["podstawa_czesciowego"],
                udzial_pojazdu=None if zakup["udzial_pojazdu"] is None else Decimal(str(zakup["udzial_pojazdu"])),
            )
            if rejestr_zakup_id is None:
                raise RuntimeError("Zasilenie noty nie zwróciło wiersza zakupu: to błąd programu, nie danych.")
            k_43 = _jeden(conn, "SELECT k_43 FROM rejestr_vat_zakup WHERE id = ?", (rejestr_zakup_id,))
            vat_do_odliczenia = Decimal("0") if k_43 is None or k_43["k_43"] is None else Decimal(str(k_43["k_43"]))
            vat_nieodliczony = podatek - vat_do_odliczenia

            ksiegowanie = kpir_model.zaksieguj_fakture_zakupu(
                conn,
                nota_id,
                miesiac=miesiac_wpisu,
                kolumna_kosztu=str(slad["kolumna"]),
                srodek_trwaly=False,
                vat_nieodliczony=vat_nieodliczony,
                korekta_bledu=korekta_bledu,
                miesiac_pierwotny_zamkniety=zamkniety_pierwotny,
                samochod_rodzaj=kpir_model.SAMOCHOD_BEZ_LIMITU,
            )
            if ksiegowanie is None:
                raise RuntimeError("Księgowanie noty zwróciło brak wpisu: to błąd programu, nie danych.")

            dziennik.zapisz(
                conn,
                operacja="korekta_importu_uslug_zapisana",
                encja="faktura_zakupu",
                encja_id=nota_id,
                dane_po={
                    "koryguje_faktura_zakupu_id": faktura_zakupu_id,
                    "data_otrzymania": data_otrzymania.isoformat(),
                    "przyczyna_korekty": przyczyna_korekty,
                    "kwota_netto_roznicy": str(roznica),
                    "okres_vat": okres_vat,
                    "miesiac_kpir": miesiac_wpisu,
                },
            )
            # Nota zmienia rejestr i KPiR za rok pierwotnej i za rok noty, więc eksport odświeża oba, jak zakup.
            lata_eksportu = sorted({int(okres_vat[:4]), int(miesiac_wpisu[:4])})
            for rok in lata_eksportu:
                eksportuj_po_zmianie(cfg, conn, rok)
            uwaga = _zdanie_o_zlozonym_okresie_zakupu(cfg, conn, okres_vat)
            return WynikKorektyImportuUslug(
                faktura_zakupu_id=nota_id,
                pierwotna_faktura_zakupu_id=faktura_zakupu_id,
                kpir_wpis_id=ksiegowanie.wpis_id,
                miesiac_kpir=miesiac_wpisu,
                okres_vat=okres_vat,
                netto_pln=netto_pln,
                podatek_pln=podatek,
                uwaga_jpk=uwaga,
                koszt_opis=opis_kosztu_zakupu(ksiegowanie),
            )
