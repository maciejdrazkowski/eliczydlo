"""Usługa kontroli celno-skarbowych: wpisy, odczyt, korekta w trakcie kontroli i jej odmowy."""

from __future__ import annotations

import re
from datetime import date
from typing import assert_never

from eliczydlo.moduly.ordynacja import baza_kontrola_kas as baza
from eliczydlo.moduly.ordynacja.dane_kontrola_kas import (
    DaneKorektyKas,
    KoniecKontroliKas,
    KontrolaKas,
    ListaKontroliKas,
    PokazKontroleKas,
    PrzyczynaKorektyKas,
    UzupelnijKontroleKas,
    WierszKontroliKas,
    WycofajKontroleKas,
    WynikKontroliKas,
    ZakonczKontroleKas,
    ZapiszKontroleKas,
)
from eliczydlo.moduly.ordynacja.dane_postepowania import PodatekPostepowania, RodzajPostepowania
from eliczydlo.moduly.ordynacja.podstawy import KAS_62_4, KAS_82_3
from eliczydlo.moduly.ordynacja.reguly_kontrola_kas import PRAWO_DO_KOREKTY_KAS
from eliczydlo.moduly.ordynacja.usluga_postepowania import postepowania
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

KODY_ODMOW: tuple[str, ...] = (
    "ordynacja.korekta_kas_po_terminie",
    "ordynacja.kontrola_kas_bez_postepowania",
    "ordynacja.kontrola_kas_dzien",
    "ordynacja.kontrola_kas_okres",
    "ordynacja.kontrola_kas_miesiac",
    "ordynacja.kontrola_kas_nieznana",
    "ordynacja.kontrola_kas_zakonczona",
    "ordynacja.kontrola_kas_trwa",
    "ordynacja.kontrola_kas_nieprawidlowosci",
    "ordynacja.kontrola_kas_uzupelnienie",
    "ordynacja.kontrola_kas_kolejnosc",
)

_TABELA = "kontrola_celno_skarbowa"
# Miesiąc w postaci RRRR-MM, np. 2026-10.
_MIESIAC = re.compile(r"\d{4}-(0[1-9]|1[0-2])")


def kontrole_kas(k: Kontekst, podatek: PodatekPostepowania, okres: Okres) -> tuple[KontrolaKas, ...]:
    return baza.dla_podatku_okresu(k.conn, podatek, okres)


def prawo_do_korekty_kas(
    k: Kontekst, podatek: PodatekPostepowania, okres: Okres, dzien: date
) -> tuple[Obliczenie, ...]:
    return tuple(_prawo(k, kontrola, dzien) for kontrola in kontrole_kas(k, podatek, okres))


def sprawdz_korekte_kas(k: Kontekst, podatek: PodatekPostepowania, okres: Okres, dzien: date) -> None:
    """Odmawia korekty, gdy któraś kontrola celno-skarbowa za ten okres ją wyklucza."""
    for kontrola in kontrole_kas(k, podatek, okres):
        przyczyna = _przyczyna(_prawo(k, kontrola, dzien))
        match przyczyna:
            case PrzyczynaKorektyKas.BRAK:
                continue
            case PrzyczynaKorektyKas.PO_TERMINIE_KAS:
                raise Odmowa(
                    "ordynacja.korekta_kas_po_terminie",
                    "Minęło 14 dni na korektę w tej kontroli.",
                    "Poczekaj na zakończenie sprawy albo zapytaj doradcę.",
                    pole="dzien",
                    przepisy=(KAS_62_4, KAS_82_3),
                )
            case PrzyczynaKorektyKas.PRZEKSZTALCONA:
                _sprawdz_postepowanie(k, podatek, okres, kontrola)
            case _:
                assert_never(przyczyna)


def lista(k: Kontekst, p: PokazKontroleKas) -> ListaKontroliKas:
    dzis = k.zegar.dzis()
    return ListaKontroliKas(
        wiersze=tuple(_wiersz(kontrola, _prawo(k, kontrola, dzis)) for kontrola in baza.wszystkie(k.conn)),
        uwagi=(),
    )


def zapisz(k: Kontekst, p: ZapiszKontroleKas) -> WynikKontroliKas:
    okres = _okres(p)
    _nie_przyszle(k, p.doreczono_upowaznienie, "doreczono_upowaznienie")
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        kontrola_id = baza.dodaj(k.conn, p, okres, teraz)
        wpis = _wpis(k, kontrola_id)
        dziennik.zapisz(k, "ordynacja.kontrola_kas_dodaj", _TABELA, kontrola_id, None, wpis)
    return WynikKontroliKas(kontrola_id, wpis, _zdanie("Dodano kontrolę celno-skarbową.", k, wpis))


def zakoncz(k: Kontekst, p: ZakonczKontroleKas) -> WynikKontroliKas:
    with transakcja(k.conn):
        przed = _sprawdz_zakonczenie(k, p)
        baza.zakoncz(k.conn, p.kontrola_id, p.zakonczono, p.koniec, p.nieprawidlowosci)
        po = _wpis(k, p.kontrola_id)
        dziennik.zapisz(k, "ordynacja.kontrola_kas_zakoncz", _TABELA, p.kontrola_id, przed, po)
    return WynikKontroliKas(p.kontrola_id, po, _zdanie("Zakończono kontrolę.", k, po))


def uzupelnij(k: Kontekst, p: UzupelnijKontroleKas) -> WynikKontroliKas:
    with transakcja(k.conn):
        przed = _sprawdz_uzupelnienie(k, p)
        baza.uzupelnij(k.conn, p.kontrola_id, p.uwzgledniono, p.przeksztalcono)
        po = _wpis(k, p.kontrola_id)
        dziennik.zapisz(k, "ordynacja.kontrola_kas_uzupelnij", _TABELA, p.kontrola_id, przed, po)
    return WynikKontroliKas(p.kontrola_id, po, _zdanie("Uzupełniono kontrolę.", k, po))


def wycofaj(k: Kontekst, p: WycofajKontroleKas) -> WynikKontroliKas:
    # Wpis wycofany nie wraca z odczytu, więc wynik niesie stan sprzed wycofania.
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        przed = _wpis(k, p.kontrola_id)
        baza.wycofaj(k.conn, p.kontrola_id, p.powod, teraz)
        dziennik.zapisz(k, "ordynacja.kontrola_kas_wycofaj", _TABELA, p.kontrola_id, przed, None, powod=p.powod)
    return WynikKontroliKas(p.kontrola_id, przed, "Wycofano kontrolę.")


def _prawo(k: Kontekst, kontrola: KontrolaKas, dzien: date) -> Obliczenie:
    return policz(
        PRAWO_DO_KOREKTY_KAS,
        DaneKorektyKas(dzien=dzien, kontrola=kontrola),
        cechy=k.firma.na_dzien(dzien),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )


def _przyczyna(obliczenie: Obliczenie) -> PrzyczynaKorektyKas:
    return PrzyczynaKorektyKas[str(obliczenie.ustalenie("przyczyna").wartosc)]


def _termin(obliczenie: Obliczenie) -> date | None:
    # Reguła liczy najwyżej jeden z dwóch terminów: w trakcie kontroli albo po wyniku.
    termin = obliczenie.termin("termin_kontroli") or obliczenie.termin("termin_wyniku")
    return None if termin is None else termin.dzien


def _wiersz(kontrola: KontrolaKas, obliczenie: Obliczenie) -> WierszKontroliKas:
    return WierszKontroliKas(
        id=kontrola.id,
        podatek=kontrola.podatek,
        okres=kontrola.okres,
        doreczono_upowaznienie=kontrola.doreczono_upowaznienie,
        zakonczono=kontrola.zakonczono,
        koniec=kontrola.koniec,
        nieprawidlowosci=kontrola.nieprawidlowosci,
        uwzgledniono=kontrola.uwzgledniono,
        przeksztalcono=kontrola.przeksztalcono,
        korekta_do=_termin(obliczenie),
    )


def _zdanie(poczatek: str, k: Kontekst, kontrola: KontrolaKas) -> str:
    obliczenie = _prawo(k, kontrola, k.zegar.dzis())
    czesci = [poczatek]
    termin = _termin(obliczenie)
    if termin is not None:
        czesci.append(f"Korektę złóż najpóźniej {termin:%d.%m.%Y}.")
    if obliczenie.ustalenie("nie_cofa_ustalen").wartosc is True:
        czesci.append("Korekta nie może cofać ustaleń tej kontroli.")
    if obliczenie.ustalenie("zgodna_z_wynikiem").wartosc is True:
        czesci.append("Korekta musi zgadzać się z wynikiem kontroli w całości albo w części.")
    return " ".join(czesci)


def _sprawdz_postepowanie(k: Kontekst, podatek: PodatekPostepowania, okres: Okres, kontrola: KontrolaKas) -> None:
    # Przekształcenie zamienia kontrolę w postępowanie, więc jego wpis musi być na liście tego podatku i okresu.
    wpisy = postepowania(k, podatek, okres)
    if not any(
        wpis.rodzaj is RodzajPostepowania.POSTEPOWANIE and wpis.wszczeto == kontrola.przeksztalcono
        for wpis in wpisy
    ):
        raise Odmowa(
            "ordynacja.kontrola_kas_bez_postepowania",
            "Kontrola zmieniła się w postępowanie, którego nie ma na liście.",
            "Dodaj postępowanie z dniem doręczenia postanowienia.",
            pole="okres",
        )


def _sprawdz_zakonczenie(k: Kontekst, p: ZakonczKontroleKas) -> KontrolaKas:
    wpis = _wpis(k, p.kontrola_id)
    if wpis.zakonczono is not None:
        raise Odmowa(
            "ordynacja.kontrola_kas_zakonczona",
            "Ta kontrola jest już zakończona.",
            "Zostaw wpis bez zmian.",
            pole="kontrola_id",
        )
    _nie_przyszle(k, p.zakonczono, "zakonczono")
    _nie_przed(p.zakonczono, wpis.doreczono_upowaznienie, "zakonczono")
    match p.koniec:
        case KoniecKontroliKas.WYNIK:
            if p.nieprawidlowosci is None:
                raise Odmowa(
                    "ordynacja.brak_wyniku_kas",
                    "Nie wiadomo, czy kontrola wykazała nieprawidłowości.",
                    "Przepisz odpowiedź z wyniku kontroli.",
                    pole="nieprawidlowosci",
                    przepisy=(KAS_82_3,),
                )
        case KoniecKontroliKas.ZAWIADOMIENIE:
            if p.nieprawidlowosci is not None:
                raise Odmowa(
                    "ordynacja.kontrola_kas_nieprawidlowosci",
                    "Nieprawidłowości podaje się tylko przy wyniku kontroli.",
                    "Zostaw to pole puste.",
                    pole="nieprawidlowosci",
                )
        case _:
            assert_never(p.koniec)
    return wpis


def _sprawdz_uzupelnienie(k: Kontekst, p: UzupelnijKontroleKas) -> KontrolaKas:
    wpis = _wpis(k, p.kontrola_id)
    if wpis.zakonczono is None:
        raise Odmowa(
            "ordynacja.kontrola_kas_trwa",
            "Ta kontrola jeszcze trwa.",
            "Uzupełnij wpis po zakończeniu kontroli.",
            pole="kontrola_id",
        )
    if wpis.koniec is not KoniecKontroliKas.WYNIK or wpis.nieprawidlowosci is not True:
        raise Odmowa(
            "ordynacja.kontrola_kas_uzupelnienie",
            "Korekta po wyniku dotyczy tylko kontroli z nieprawidłowościami.",
            "Zostaw pola puste.",
            pole="kontrola_id",
        )
    if p.uwzgledniono is None and p.przeksztalcono is None:
        raise Odmowa(
            "ordynacja.kontrola_kas_uzupelnienie",
            "Podaj dzień uwzględnienia albo przekształcenia.",
            "Wpisz dzień z potwierdzenia doręczenia.",
            pole="uwzgledniono",
        )
    if p.uwzgledniono is not None:
        _nie_przyszle(k, p.uwzgledniono, "uwzgledniono")
        _nie_przed(p.uwzgledniono, wpis.zakonczono, "uwzgledniono")
    if p.przeksztalcono is not None:
        _nie_przyszle(k, p.przeksztalcono, "przeksztalcono")
        _nie_przed(p.przeksztalcono, wpis.zakonczono, "przeksztalcono")
    return wpis


def _okres(p: ZapiszKontroleKas) -> Okres:
    od = _miesiac(p.od_miesiaca, "od_miesiaca")
    do = _miesiac(p.do_miesiaca, "do_miesiaca")
    if do.do < od.od:
        raise Odmowa(
            "ordynacja.kontrola_kas_okres",
            "Koniec okresu jest przed początkiem.",
            "Popraw miesiące.",
            pole="do_miesiaca",
        )
    return Okres(od.od, do.do)


def _miesiac(tekst: str, pole: str) -> Okres:
    if _MIESIAC.fullmatch(tekst) is None:
        raise Odmowa(
            "ordynacja.kontrola_kas_miesiac",
            "Miesiąc podaj w postaci RRRR-MM.",
            "Wpisz na przykład 2026-10.",
            pole=pole,
        )
    rok, miesiac = tekst.split("-")
    return Okres.miesiac(int(rok), int(miesiac))


def _nie_przyszle(k: Kontekst, dzien: date, pole: str) -> None:
    if dzien > k.zegar.dzis():
        raise Odmowa(
            "ordynacja.kontrola_kas_dzien",
            "Ta data jeszcze nie nadeszła.",
            "Wpisz dzień z potwierdzenia doręczenia.",
            pole=pole,
        )


def _nie_przed(dzien: date, poprzedni: date, pole: str) -> None:
    if dzien < poprzedni:
        raise Odmowa(
            "ordynacja.kontrola_kas_kolejnosc",
            "Ta data jest wcześniejsza niż poprzednie zdarzenie kontroli.",
            "Popraw datę.",
            pole=pole,
        )


def _wpis(k: Kontekst, kontrola_id: int) -> KontrolaKas:
    wpis = baza.wczytaj(k.conn, kontrola_id)
    if wpis is None:
        raise Odmowa(
            "ordynacja.kontrola_kas_nieznana",
            "Nie ma takiej kontroli.",
            "Odśwież listę i wybierz kontrolę jeszcze raz.",
            pole="kontrola_id",
        )
    return wpis
