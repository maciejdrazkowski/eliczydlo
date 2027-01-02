"""Usługa wyciągów: wgranie pliku, rozjazdy salda i ciągłości oraz ich wyjaśnienia i cofnięcia."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import PurePath
from typing import NamedTuple

from eliczydlo.moduly.bank import baza_rachunek, baza_wyciag
from eliczydlo.moduly.bank import skrot as skroty
from eliczydlo.moduly.bank.czytaj_csv import czytaj_csv
from eliczydlo.moduly.bank.czytaj_mt940 import czytaj_mt940
from eliczydlo.moduly.bank.dane_plik import PROFIL_DOMYSLNY, PozycjaPliku, ProfilCsv, WyciagPliku
from eliczydlo.moduly.bank.dane_wyciag import (
    LIMIT_PLIKU_WYCIAGU_BAJTOW,
    CofnijWyjasnienie,
    ListaRozjazdow,
    PokazRozjazdy,
    Rozjazd,
    WgranyWyciag,
    WgrajWyciag,
    WyjasnijRozjazd,
    WynikWgrania,
    ZapisanaDecyzja,
)
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.plik import zapisz_plik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.transakcja import transakcja

# Profile banków znane programowi. Inne profile przychodzą z konfiguracji firmy, gdy ją dopiszemy.
_PROFILE: dict[str, ProfilCsv] = {PROFIL_DOMYSLNY.nazwa: PROFIL_DOMYSLNY}


class _Pozycja(NamedTuple):
    dane: PozycjaPliku
    skrot: str
    znana: bool


class _Plan(NamedTuple):
    # Wszystko, co wiadomo o wyciągu przed zapisem: odmowy już przeszły, żadnego wiersza jeszcze nie ma.
    wyciag: WyciagPliku
    rachunek: str
    skrot: str
    wyciag_id: int | None
    pozycje: tuple[_Pozycja, ...]
    roznica_wewnetrzna: Decimal | None


class _Wpis(NamedTuple):
    tabela: str
    wiersz_id: int
    po: str


def wgraj_wyciag(k: Kontekst, w: WgrajWyciag) -> WynikWgrania:
    if k.id_polecenia is None:
        raise ValueError("Wgranie wyciągu bez id_polecenia to błąd programu: plik potrzebuje numeru polecenia.")
    if len(w.plik.tresc) > LIMIT_PLIKU_WYCIAGU_BAJTOW:
        raise Odmowa(
            "bank.plik_za_duzy",
            "Plik ma więcej niż 20 MB.",
            "Pobierz wyciąg za krótszy okres.",
            pole="plik",
        )
    profil = _profil(w.profil)
    powod = _powod(w.powod_rozjazdu)
    wyciagi = _czytaj(w.plik, profil)
    # Wszystkie odmowy padają tutaj, przed pierwszym zapisem. Sam zapis idzie w jednej transakcji.
    plany = _plany(k, wyciagi, w.rachunek_id, powod)
    uwagi = _uwagi_rachunkow(k, plany)
    if all(p.wyciag_id is not None and all(poz.znana for poz in p.pozycje) for p in plany):
        return WynikWgrania(
            wyciagi=tuple(_bez_zapisu(p) for p in plany),
            uwagi=uwagi,
            zdanie="Ten wyciąg jest już wczytany.",
        )

    wpisy: list[_Wpis] = []
    wyniki: list[WgranyWyciag] = []
    with transakcja(k.conn):
        plik = zapisz_plik(
            k.conn,
            w.plik,
            k.katalog_plikow,
            id_polecenia=k.id_polecenia,
            teraz=k.zegar.teraz(),
        )
        for plan in plany:
            wynik, uwaga = _zapisz_wyciag(k, plan, w.plik.nazwa, plik.id, powod, wpisy)
            wyniki.append(wynik)
            uwagi = (*uwagi, *uwaga)
        # Dziennik idzie na końcu, po wszystkich wierszach, w tej samej transakcji.
        for wpis in wpisy:
            dziennik.zapisz(k, "bank.wyciag_wgraj", wpis.tabela, wpis.wiersz_id, None, wpis.po)

    nowe = sum(wynik.nowe for wynik in wyniki)
    pominiete = sum(wynik.pominiete for wynik in wyniki)
    return WynikWgrania(
        wyciagi=tuple(wyniki),
        uwagi=uwagi,
        zdanie=f"Wczytano {nowe} operacji, pominięto {pominiete}.",
    )


def rozjazdy(k: Kontekst, p: PokazRozjazdy) -> ListaRozjazdow:
    powody = {(d.wyciag_id, d.poprzedni_wyciag_id): d.powod for d in baza_wyciag.aktywne_decyzje(k.conn)}
    wiersze: list[Rozjazd] = []
    for rachunek in baza_wyciag.rachunki_z_wyciagami(k.conn):
        ciag = baza_wyciag.wyciagi_z_saldami(k.conn, rachunek)
        for poprzedni, nastepny in zip(ciag, ciag[1:]):
            # Wyciągi z brakiem salda nie wchodzą do ciągu, więc typy tu już są pewne.
            if poprzedni.saldo_zamkniecia is None or nastepny.saldo_otwarcia is None:
                continue
            roznica = nastepny.saldo_otwarcia - poprzedni.saldo_zamkniecia
            # Wyjaśniony rozjazd znika z listy, a cofnięcie wyjaśnienia przywraca go.
            if roznica == 0 or (nastepny.id, poprzedni.id) in powody or not _w_okresie(nastepny.data_zamkniecia, p):
                continue
            wiersze.append(
                Rozjazd(
                    id=nastepny.id,
                    poprzedni_id=poprzedni.id,
                    rachunek=rachunek,
                    dzien=nastepny.data_zamkniecia,
                    oczekiwane=poprzedni.saldo_zamkniecia,
                    jest=nastepny.saldo_otwarcia,
                    roznica=roznica,
                    powod=None,
                )
            )
    wiersze.sort(key=lambda r: (r.dzien or date.min, r.rachunek, r.id))
    return ListaRozjazdow(wiersze=tuple(wiersze), uwagi=())


def wyjasnij_rozjazd(k: Kontekst, p: WyjasnijRozjazd) -> ZapisanaDecyzja:
    powod = _powod_wymagany(p.powod)
    if k.id_polecenia is None:
        raise ValueError("Wyjaśnienie rozjazdu bez id_polecenia to błąd programu.")
    with transakcja(k.conn):
        roznica = _roznica(k, p.wyciag_id, p.poprzedni_id)
        if roznica == 0:
            raise Odmowa("bank.rozjazdu_nie_ma", "Te salda się zgadzają.", "Nic nie trzeba robić.", pole="wyciag_id")
        if baza_wyciag.aktywna_decyzja(k.conn, p.wyciag_id, p.poprzedni_id) is not None:
            raise Odmowa(
                "bank.rozjazd_wyjasniony",
                "Ten rozjazd jest już wyjaśniony.",
                "Cofnij poprzednie wyjaśnienie, jeśli chcesz je zmienić.",
                pole="wyciag_id",
            )
        decyzja_id = baza_wyciag.wstaw_decyzje(
            k.conn,
            wyciag_id=p.wyciag_id,
            poprzedni_id=p.poprzedni_id,
            roznica=_tekst_kwoty(roznica),
            powod=powod,
            cofa_id=None,
            powod_cofniecia=None,
            utworzono=chwila_utc(k.zegar.teraz()),
        )
        dziennik.zapisz(k, "bank.rozjazd_wyjasnij", "wyciag_rozjazd_decyzja", decyzja_id, None, powod)
    return ZapisanaDecyzja(id=decyzja_id)


def cofnij_wyjasnienie(k: Kontekst, p: CofnijWyjasnienie) -> ZapisanaDecyzja:
    powod = _powod_wymagany(p.powod)
    with transakcja(k.conn):
        decyzja = baza_wyciag.decyzja_po_id(k.conn, p.decyzja_id)
        if decyzja is None or decyzja.cofa_id is not None or baza_wyciag.czy_cofnieta(k.conn, decyzja.id):
            raise Odmowa(
                "bank.brak_decyzji",
                "Nie ma takiej aktywnej decyzji o rozjeździe.",
                "Odśwież listę rozjazdów.",
                pole="decyzja_id",
            )
        # Cofnięcie to nowy wiersz, który wskazuje decyzję. Stary wiersz zostaje w bazie jako dowód.
        cofniecie_id = baza_wyciag.wstaw_decyzje(
            k.conn,
            wyciag_id=decyzja.wyciag_id,
            poprzedni_id=decyzja.poprzedni_wyciag_id,
            roznica=_tekst_kwoty(decyzja.roznica_wal),
            powod=decyzja.powod,
            cofa_id=decyzja.id,
            powod_cofniecia=powod,
            utworzono=chwila_utc(k.zegar.teraz()),
        )
        dziennik.zapisz(k, "bank.rozjazd_cofnij", "wyciag_rozjazd_decyzja", cofniecie_id, None, powod)
    return ZapisanaDecyzja(id=cofniecie_id)


def _profil(nazwa: str | None) -> ProfilCsv:
    if nazwa is None:
        return PROFIL_DOMYSLNY
    profil = _PROFILE.get(nazwa)
    if profil is None:
        raise Odmowa("bank.nieznany_profil", "Nie ma takiego profilu banku.", "Wybierz profil z listy.", pole="profil")
    return profil


def _czytaj(plik: Plik, profil: ProfilCsv) -> tuple[WyciagPliku, ...]:
    # Rozszerzenie `.csv` to CSV z profilem, każdy inny plik czytamy jako MT940.
    if PurePath(plik.nazwa).suffix.lower() == ".csv":
        return czytaj_csv(plik.tresc, profil)
    return czytaj_mt940(plik.tresc)


def _plany(k: Kontekst, wyciagi: tuple[WyciagPliku, ...], rachunek_id: int | None, powod: str | None) -> tuple[_Plan, ...]:
    # Liczniki powtórek idą przez cały plik, bo powtórka w kolejnym wyciągu tego samego pliku też jest powtórką.
    liczniki: dict[tuple[object, ...], int] = {}
    plany: list[_Plan] = []
    for wyciag in wyciagi:
        rachunek = _rachunek(k, wyciag.rachunek, rachunek_id)
        pozycje = tuple(_pozycje(k, wyciag, rachunek, liczniki))
        skrot = skroty.skrot_wyciagu(
            rachunek,
            wyciag.numer,
            wyciag.data_otwarcia,
            wyciag.saldo_otwarcia,
            wyciag.data_zamkniecia,
            wyciag.saldo_zamkniecia,
            tuple(poz.skrot for poz in pozycje),
        )
        wyciag_id = baza_wyciag.wyciag_po_skrocie(k.conn, skrot)
        roznica: Decimal | None = None
        # Rozjazd wewnętrzny sprawdzamy tylko przy nowym wyciągu. Wyciąg już wczytany był zapisany z powodem albo bez różnicy.
        if wyciag_id is None:
            roznica = _roznica_wewnetrzna(wyciag)
            if roznica is not None and powod is None:
                raise Odmowa(
                    "bank.rozjazd_salda",
                    f"Saldo końcowe różni się od sumy operacji o {_opis_kwoty(roznica, wyciag.waluta)}.",
                    "Pobierz pełny wyciąg albo podaj powód różnicy.",
                    pole="powod_rozjazdu",
                )
        plany.append(_Plan(wyciag, rachunek, skrot, wyciag_id, pozycje, roznica))
    return tuple(plany)


def _pozycje(
    k: Kontekst, wyciag: WyciagPliku, rachunek: str, liczniki: dict[tuple[object, ...], int]
) -> list[_Pozycja]:
    wynik: list[_Pozycja] = []
    for dane in wyciag.pozycje:
        klucz: tuple[object, ...] = (
            rachunek,
            dane.data_waluty,
            dane.data_ksiegowania,
            dane.kwota,
            dane.saldo_po,
            dane.opis,
            dane.kontrahent_rachunek,
            dane.referencja,
        )
        liczniki[klucz] = liczniki.get(klucz, 0) + 1
        skrot = skroty.skrot_pozycji(
            rachunek,
            dane.data_waluty,
            dane.data_ksiegowania,
            dane.kwota,
            dane.saldo_po,
            dane.opis,
            dane.kontrahent_rachunek,
            dane.referencja,
            liczniki[klucz],
        )
        wynik.append(_Pozycja(dane, skrot, baza_wyciag.pozycja_po_skrocie_istnieje(k.conn, skrot)))
    return wynik


def _rachunek(k: Kontekst, z_pliku: str | None, rachunek_id: int | None) -> str:
    wybrany: str | None = None
    if rachunek_id is not None:
        wiersz = baza_rachunek.wiersz_po_id(k.conn, rachunek_id)
        if wiersz is None:
            raise Odmowa("bank.brak_rachunku", "Nie ma takiego rachunku.", "Odśwież listę.", pole="rachunek_id")
        wybrany = wiersz[5]
    if z_pliku is None:
        if wybrany is None:
            raise Odmowa(
                "bank.ktory_rachunek",
                "Plik nie podaje numeru rachunku.",
                "Wybierz rachunek, z którego jest ten wyciąg.",
                pole="rachunek_id",
            )
        return wybrany
    if wybrany is not None and wybrany != z_pliku:
        raise Odmowa(
            "bank.inny_rachunek",
            f"Plik dotyczy rachunku {z_pliku}.",
            "Wybierz ten rachunek albo zostaw pole puste.",
            pole="rachunek_id",
        )
    return z_pliku


def _roznica_wewnetrzna(wyciag: WyciagPliku) -> Decimal | None:
    # Bez któregoś salda nie ma rozjazdu, bo nie ma z czym go porównać.
    if wyciag.saldo_otwarcia is None or wyciag.saldo_zamkniecia is None:
        return None
    oczekiwane = wyciag.saldo_otwarcia + sum((p.kwota for p in wyciag.pozycje), Decimal("0"))
    roznica = wyciag.saldo_zamkniecia - oczekiwane
    return None if roznica == 0 else roznica


def _zapisz_wyciag(
    k: Kontekst, plan: _Plan, nazwa_pliku: str, plik_id: int, powod: str | None, wpisy: list[_Wpis]
) -> tuple[WgranyWyciag, tuple[str, ...]]:
    utworzono = chwila_utc(k.zegar.teraz())
    wyciag = plan.wyciag
    nowe = [poz for poz in plan.pozycje if not poz.znana]
    uwagi: list[str] = []
    rozjazd: Decimal | None = None
    if plan.wyciag_id is None:
        wyciag_id = baza_wyciag.wstaw_wyciag(
            k.conn,
            rachunek=plan.rachunek,
            format=wyciag.format.name.lower(),
            numer=wyciag.numer,
            waluta=wyciag.waluta,
            saldo_otwarcia=_tekst_kwoty(wyciag.saldo_otwarcia),
            saldo_zamkniecia=_tekst_kwoty(wyciag.saldo_zamkniecia),
            data_otwarcia=_tekst_dnia(wyciag.data_otwarcia),
            data_zamkniecia=_tekst_dnia(wyciag.data_zamkniecia),
            suma=_kwota_tekst(sum((poz.dane.kwota for poz in plan.pozycje), Decimal("0"))),
            nazwa_pliku=nazwa_pliku,
            plik_id=plik_id,
            skrot=plan.skrot,
            utworzono=utworzono,
        )
        wpisy.append(_Wpis("wyciag", wyciag_id, plan.skrot))
        if plan.roznica_wewnetrzna is not None and powod is not None:
            decyzja_id = baza_wyciag.wstaw_decyzje(
                k.conn,
                wyciag_id=wyciag_id,
                poprzedni_id=None,
                roznica=_tekst_kwoty(plan.roznica_wewnetrzna),
                powod=powod,
                cofa_id=None,
                powod_cofniecia=None,
                utworzono=utworzono,
            )
            wpisy.append(_Wpis("wyciag_rozjazd_decyzja", decyzja_id, powod))
            rozjazd = plan.roznica_wewnetrzna
        rozjazd_ciaglosci = _ciaglosc(k, wyciag_id)
        if rozjazd_ciaglosci is not None:
            rozjazd = rozjazd_ciaglosci
            uwagi.append(
                f"Saldo otwarcia tego wyciągu różni się od zamknięcia poprzedniego o {_opis_kwoty(rozjazd_ciaglosci, None)}."
            )
    else:
        wyciag_id = plan.wyciag_id

    podobne = 0
    for poz in nowe:
        dane = poz.dane
        wpisy.append(
            _Wpis(
                "wyciag_pozycja",
                baza_wyciag.wstaw_pozycje(
                    k.conn,
                    wyciag_id=wyciag_id,
                    kolejnosc=dane.kolejnosc,
                    rachunek=plan.rachunek,
                    waluta=dane.waluta,
                    data_waluty=dane.data_waluty.isoformat(),
                    data_ksiegowania=_tekst_dnia(dane.data_ksiegowania),
                    kwota=_kwota_tekst(dane.kwota),
                    saldo_po=_tekst_kwoty(dane.saldo_po),
                    opis=dane.opis,
                    kontrahent_nazwa=dane.kontrahent_nazwa,
                    kontrahent_rachunek=dane.kontrahent_rachunek,
                    referencja=dane.referencja,
                    skrot=poz.skrot,
                    utworzono=utworzono,
                ),
                poz.skrot,
            )
        )
        podobne += baza_wyciag.podobne_pozycje(
            k.conn,
            plan.rachunek,
            dane.data_waluty.isoformat(),
            _kwota_tekst(dane.kwota),
            poz.skrot,
            plik_id,
        )
    if podobne:
        uwagi.append(f"{podobne} operacji może się powtarzać. Sprawdź je przed przypisaniem.")
    wynik = WgranyWyciag(
        id=wyciag_id,
        rachunek=plan.rachunek,
        od=wyciag.data_otwarcia,
        do=wyciag.data_zamkniecia,
        nowe=len(nowe),
        pominiete=len(plan.pozycje) - len(nowe),
        podobne=podobne,
        rozjazd=rozjazd,
    )
    return wynik, tuple(uwagi)


def _bez_zapisu(plan: _Plan) -> WgranyWyciag:
    # Plan bez nowych pozycji i bez nowego nagłówka niczego nie zapisuje, więc id to ten istniejący wyciąg.
    if plan.wyciag_id is None:
        raise ValueError("Wyciąg bez zapisu musi mieć istniejący nagłówek; inaczej plan powinien zapisać.")
    return WgranyWyciag(
        id=plan.wyciag_id,
        rachunek=plan.rachunek,
        od=plan.wyciag.data_otwarcia,
        do=plan.wyciag.data_zamkniecia,
        nowe=0,
        pominiete=len(plan.pozycje),
        podobne=0,
        rozjazd=None,
    )


def _ciaglosc(k: Kontekst, wyciag_id: int) -> Decimal | None:
    biezacy = baza_wyciag.wyciag_po_id(k.conn, wyciag_id)
    if biezacy is None or biezacy.saldo_otwarcia is None or biezacy.saldo_zamkniecia is None:
        return None
    if biezacy.data_zamkniecia is None:
        return None
    poprzedni = baza_wyciag.poprzedni_z_saldami(k.conn, biezacy.rachunek, biezacy.data_zamkniecia, wyciag_id)
    if poprzedni is None or poprzedni.saldo_zamkniecia is None:
        return None
    roznica = biezacy.saldo_otwarcia - poprzedni.saldo_zamkniecia
    return None if roznica == 0 else roznica


def _roznica(k: Kontekst, wyciag_id: int, poprzedni_id: int | None) -> Decimal:
    # Brak wyciągu albo któregoś salda nie jest rozjazdem, więc odmowa mówi to samo co przy zgodnych saldach.
    wyciag = baza_wyciag.wyciag_po_id(k.conn, wyciag_id)
    if wyciag is None or wyciag.saldo_otwarcia is None or wyciag.saldo_zamkniecia is None:
        raise Odmowa("bank.rozjazdu_nie_ma", "Te salda się zgadzają.", "Nic nie trzeba robić.", pole="wyciag_id")
    if poprzedni_id is None:
        # Rozjazd wewnętrzny liczymy z pozycji przypisanych do wyciągu, bo tylko one mają z nim związek w bazie.
        oczekiwane = wyciag.saldo_otwarcia + baza_wyciag.suma_pozycji(k.conn, wyciag_id)
        return wyciag.saldo_zamkniecia - oczekiwane
    poprzedni = baza_wyciag.wyciag_po_id(k.conn, poprzedni_id)
    if (
        poprzedni is None
        or poprzedni.saldo_zamkniecia is None
        or poprzedni.rachunek != wyciag.rachunek
    ):
        raise Odmowa("bank.rozjazdu_nie_ma", "Te salda się zgadzają.", "Nic nie trzeba robić.", pole="poprzedni_id")
    return wyciag.saldo_otwarcia - poprzedni.saldo_zamkniecia


def _uwagi_rachunkow(k: Kontekst, plany: tuple[_Plan, ...]) -> tuple[str, ...]:
    # Jedna uwaga na każdy obcy numer, bez powtórek, gdy kilka wyciągów dotyczy tego samego rachunku.
    znane = {wiersz[5] for wiersz in baza_rachunek.wiersze(k.conn, None)}
    obce = dict.fromkeys(plan.rachunek for plan in plany if plan.rachunek not in znane)
    return tuple("Tego rachunku nie ma na liście. Dodaj go, jeżeli należy do firmy." for _ in obce)


def _w_okresie(dzien: date | None, p: PokazRozjazdy) -> bool:
    return dzien is not None and p.okres.od <= dzien <= p.okres.do


def _powod(powod: str | None) -> str | None:
    if powod is None or not powod.strip():
        return None
    return powod.strip()


def _powod_wymagany(powod: str) -> str:
    czysty = powod.strip()
    if not czysty:
        raise Odmowa("bank.brak_powodu", "Podaj powód.", "Napisz krótko, dlaczego to zmieniasz.", pole="powod")
    return czysty


def _tekst_kwoty(kwota: Decimal | None) -> str | None:
    return None if kwota is None else f"{kwota:.2f}"


def _kwota_tekst(kwota: Decimal) -> str:
    return f"{kwota:.2f}"


def _tekst_dnia(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()


def _opis_kwoty(kwota: Decimal, waluta: str | None) -> str:
    tekst = f"{abs(kwota):.2f}"
    return tekst if waluta is None else f"{tekst} {waluta}"
