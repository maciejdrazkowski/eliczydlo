"""Usługa rozrachunków: otwarcie, rozliczenie, cofnięcie, termin, listy i odczyty stanu na dzień.

Reszta rozrachunku na dzień to kwota zapisu minus rozliczenia i ich storna z dniem do tego dnia. Storno
dekretu cofa jego rozliczenia i oznacza jego rozrachunki. Dekretu ani reguł dekretu tu nie ma.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ksiegi import baza_rozrachunki
from eliczydlo.moduly.ksiegi.baza_rozrachunki import KompletRow, RozliczenieRow, ZapisRozrachunkowy
from eliczydlo.moduly.ksiegi.dane_dekret import Strona
from eliczydlo.moduly.ksiegi.dane_rozrachunki import (
    CofnijRozliczenie,
    KandydatRozliczenia,
    ListaKandydatow,
    ListaRozrachunkow,
    PokazKandydatow,
    OtworzRozrachunek,
    OtwartyRozrachunek,
    PokazRozrachunki,
    RoznicaRozrachunkow,
    RozliczRozrachunek,
    RozrachunekZWplatami,
    WierszRozrachunku,
    WplataRozrachunku,
    ZmienTermin,
)
from eliczydlo.moduly.ksiegi.usluga_okres import wymagaj_ksiag
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.zapis import dodaj_zapis, stornuj
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst, na_grosze, z_groszy
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja

_TABELA_ROZRACHUNEK = "rozrachunek"
_TABELA_ROZLICZENIE = "rozliczenie_rozrachunku"
# Syntetyki, na których bilans otwarcia otwiera rozrachunki: należności i zobowiązania, bez kasy i banku.
_SYNTETYKI_BILANSU = frozenset({"200", "210", "230", "240"})

# Kody odmów zgłaszane przez ten moduł. Kody, które biorą się z dekretu, leżą w usłudze dekretu.
KODY_ODMOW: tuple[str, ...] = (
    "ksiegi.nie_konto_rozrachunkowe",
    "ksiegi.brak_zapisu",
    "ksiegi.rozrachunek_juz_jest",
    "ksiegi.rozrachunek_termin_zly",
    "ksiegi.brak_rozrachunku",
    "ksiegi.rozrachunek_rozliczony",
    "ksiegi.rozliczenie_inne_konto",
    "ksiegi.rozliczenie_ponad_reszte",
    "ksiegi.rozliczenie_juz_jest",
    "ksiegi.rozliczenie_przed_ujeciem",
    "ksiegi.brak_rozliczenia",
    "ksiegi.rozliczenie_cofniete",
)


def otworz_rozrachunek(k: Kontekst, p: OtworzRozrachunek) -> int:
    with transakcja(k.conn):
        return otworz_rozrachunek_w_transakcji(k, p)


def otworz_rozrachunek_w_transakcji(k: Kontekst, p: OtworzRozrachunek) -> int:
    zapis = baza_rozrachunki.zapis(k.conn, p.zapis_id)
    if zapis is None:
        raise Odmowa("ksiegi.brak_zapisu", "Nie ma takiego zapisu.", "Wybierz zapis z dziennika.", pole="zapis_id")
    if not zapis.zatwierdzono:
        raise Odmowa(
            "ksiegi.dekret_roboczy", "Dekret nie jest jeszcze zaksięgowany.", "Najpierw go zatwierdź.", pole="zapis_id"
        )
    if zapis.rodzaj_zapisu == "storno" or zapis.stornowany_dzien is not None:
        raise Odmowa(
            "ksiegi.juz_stornowany",
            "Ten dekret ma już storno albo sam jest stornem.",
            "Zapisz nowy dekret.",
            pole="zapis_id",
        )
    if not _analityka_zespolu_2(zapis.konto_numer):
        raise Odmowa(
            "ksiegi.nie_konto_rozrachunkowe",
            "Rozrachunek powstaje tylko na koncie analitycznym zespołu 2.",
            "Użyj konta kontrahenta, na przykład 200.1122003017.",
            pole="zapis_id",
        )
    if baza_rozrachunki.rozrachunek_dla_zapisu(k.conn, zapis.id) is not None:
        raise Odmowa(
            "ksiegi.rozrachunek_juz_jest",
            "Ten zapis już otwiera rozrachunek.",
            "Zmień termin w istniejącym rozrachunku.",
            pole="zapis_id",
        )
    if p.termin is not None and p.termin < zapis.data_operacji:
        raise _termin_zly(zapis.data_operacji)
    wymagaj_ksiag(k, zapis.data_ujecia)
    rozrachunek_id = dodaj_zapis(
        k.conn,
        _TABELA_ROZRACHUNEK,
        {"zapis_id": p.zapis_id, "kontrahent_id": p.kontrahent_id, "termin": _iso(p.termin)},
        teraz=k.zegar.teraz(),
    )
    dziennik.zapisz(k, "ksiegi.rozrachunek_otworz", _TABELA_ROZRACHUNEK, rozrachunek_id, None, p)
    return rozrachunek_id


def otworz_bilansowe_w_transakcji(k: Kontekst, dekret_id: int) -> None:
    # Bilans otwarcia otwiera rozrachunki bez kontrahenta i terminu. Użytkownik je uzupełni później.
    for zapis in baza_rozrachunki.zapisy_dekretu(k.conn, dekret_id):
        if _bilansowy_rozrachunkowy(zapis.konto_numer):
            otworz_rozrachunek_w_transakcji(k, OtworzRozrachunek(zapis_id=zapis.id, kontrahent_id=None, termin=None))


def zmien_termin(k: Kontekst, p: ZmienTermin) -> None:
    with transakcja(k.conn):
        wymagaj_ksiag(k, p.termin)
        rozrachunek = _czynny_rozrachunek(k, p.rozrachunek_id)
        zapis = _zapis_rozrachunku(k, rozrachunek)
        if p.termin < zapis.data_operacji:
            raise _termin_zly(zapis.data_operacji)
        baza_rozrachunki.ustaw_termin(k.conn, rozrachunek.id, p.termin)
        dziennik.zapisz(k, "ksiegi.rozrachunek_termin", _TABELA_ROZRACHUNEK, rozrachunek.id, None, p)


def rozlicz_rozrachunek(k: Kontekst, p: RozliczRozrachunek) -> int:
    with transakcja(k.conn):
        return rozlicz_rozrachunek_w_transakcji(k, p)


def rozlicz_rozrachunek_w_transakcji(k: Kontekst, p: RozliczRozrachunek) -> int:
    rozrachunek = _czynny_rozrachunek(k, p.rozrachunek_id)
    zapis_rozrachunku = _zapis_rozrachunku(k, rozrachunek)
    zapis = baza_rozrachunki.zapis(k.conn, p.zapis_id)
    if zapis is None or zapis.konto_id != zapis_rozrachunku.konto_id or _znak(zapis) == _znak(zapis_rozrachunku):
        raise _inne_konto()
    if not zapis.zatwierdzono:
        raise Odmowa(
            "ksiegi.dekret_roboczy", "Dekret nie jest jeszcze zaksięgowany.", "Najpierw go zatwierdź.", pole="zapis_id"
        )
    if zapis.rodzaj_zapisu == "storno" or zapis.stornowany_dzien is not None:
        raise Odmowa(
            "ksiegi.juz_stornowany",
            "Ten dekret ma już storno albo sam jest stornem.",
            "Zapisz nowy dekret.",
            pole="zapis_id",
        )
    wszystkie = baza_rozrachunki.rozliczenia_wszystkie(k.conn)
    rozliczenia_rozrachunku = _dla_rozrachunku(wszystkie, rozrachunek.id)
    if any(r.zapis_id == zapis.id for r in _czynne(wszystkie) if r.rozrachunek_id == rozrachunek.id):
        raise Odmowa(
            "ksiegi.rozliczenie_juz_jest",
            "Ten zapis już rozlicza ten rozrachunek.",
            "Cofnij rozliczenie i zapisz je z nową kwotą.",
            pole="zapis_id",
        )
    if p.dzien < max(zapis_rozrachunku.data_ujecia, zapis.data_ujecia):
        raise Odmowa(
            "ksiegi.rozliczenie_przed_ujeciem",
            "Rozliczenie nie może być wcześniejsze niż ujęcie obu zapisów.",
            f"Podaj dzień od {max(zapis_rozrachunku.data_ujecia, zapis.data_ujecia):%d.%m.%Y}.",
            pole="dzien",
        )
    if p.kwota <= 0:
        raise Odmowa("ksiegi.zla_kwota", "Kwota rozliczenia musi być większa od zera.", "Wpisz kwotę większą od zera.", pole="kwota")
    reszta_gr = _reszta_gr(_wartosc(zapis_rozrachunku), rozliczenia_rozrachunku)
    wolna_gr = _reszta_gr(_wartosc(zapis), _dla_zapisu(wszystkie, zapis.id))
    limit_gr = min(reszta_gr, wolna_gr)
    kwota_gr = na_grosze(p.kwota)
    if kwota_gr > limit_gr:
        raise _ponad_reszte(limit_gr)
    kwota_wal: str | None
    if zapis_rozrachunku.waluta is None:
        if p.kwota_waluty is not None:
            raise Odmowa(
                "ksiegi.zla_kwota",
                "Rozrachunek w złotych nie ma kwoty w walucie.",
                "Zostaw kwotę w walucie pustą.",
                pole="kwota_waluty",
            )
        kwota_wal = None
    else:
        if p.kwota_waluty is None or p.kwota_waluty < 0:
            raise Odmowa(
                "ksiegi.zla_kwota",
                "Rozrachunek w walucie wymaga kwoty w walucie, zero też wolno.",
                "Wpisz kwotę w walucie.",
                pole="kwota_waluty",
            )
        reszta_wal = _reszta_wal(zapis_rozrachunku.kwota_wal, rozliczenia_rozrachunku)
        wolna_wal = _reszta_wal(zapis.kwota_wal, _dla_zapisu(wszystkie, zapis.id))
        limit_wal = min(reszta_wal, wolna_wal)
        if p.kwota_waluty > limit_wal:
            raise _ponad_reszte(limit_wal)
        kwota_wal = str(p.kwota_waluty)
    rozliczenie_id = dodaj_zapis(
        k.conn,
        _TABELA_ROZLICZENIE,
        {
            "rozrachunek_id": rozrachunek.id,
            "zapis_id": zapis.id,
            "dzien": p.dzien.isoformat(),
            "kwota_gr": kwota_gr,
            "kwota_wal": kwota_wal,
            "rodzaj_zapisu": "pierwotny",
            "koryguje_id": None,
            "powod_korekty": None,
        },
        teraz=k.zegar.teraz(),
    )
    dziennik.zapisz(k, "ksiegi.rozliczenie_zapisz", _TABELA_ROZLICZENIE, rozliczenie_id, None, p)
    return rozliczenie_id


def cofnij_rozliczenie(k: Kontekst, p: CofnijRozliczenie) -> None:
    with transakcja(k.conn):
        cofnij_rozliczenie_w_transakcji(k, p)


def cofnij_rozliczenie_w_transakcji(k: Kontekst, p: CofnijRozliczenie) -> None:
    rozliczenie = baza_rozrachunki.rozliczenie(k.conn, p.rozliczenie_id)
    if rozliczenie is None or rozliczenie.rodzaj_zapisu != "pierwotny":
        raise Odmowa(
            "ksiegi.brak_rozliczenia", "Nie ma takiego rozliczenia.", "Wybierz rozliczenie z listy.", pole="rozliczenie_id"
        )
    if baza_rozrachunki.storno_rozliczenia(k.conn, rozliczenie.id) is not None:
        raise Odmowa(
            "ksiegi.rozliczenie_cofniete",
            "To rozliczenie jest już cofnięte.",
            "Zapisz rozliczenie od nowa.",
            pole="rozliczenie_id",
        )
    if not p.powod.strip():
        raise Odmowa("ksiegi.dekret_niepelny", "Cofnięcie wymaga powodu.", "Wpisz powód cofnięcia.", pole="powod")
    if p.dzien < rozliczenie.dzien:
        raise Odmowa(
            "ksiegi.storno_za_wczesnie",
            "Cofnięcie nie może mieć dnia wcześniejszego niż rozliczenie.",
            f"Podaj dzień od {rozliczenie.dzien:%d.%m.%Y}.",
            pole="dzien",
        )
    wymagaj_ksiag(k, p.dzien)
    _storno(k, rozliczenie, p.dzien, p.powod.strip())


def otwarte_rozrachunki(k: Kontekst, dzien: date) -> tuple[OtwartyRozrachunek, ...]:
    wymagaj_ksiag(k, dzien)
    return tuple(otwarty for _, otwarty in _otwarte(k, dzien))


def rozrachunki(k: Kontekst, p: PokazRozrachunki) -> ListaRozrachunkow:
    wymagaj_ksiag(k, p.dzien)
    wiersze: list[WierszRozrachunku] = []
    uwagi: list[str] = []
    otwarte = _otwarte(k, p.dzien)
    for wiersz, otwarty in otwarte:
        if otwarty.termin is None:
            uwagi.append(f"Rozrachunek na koncie {otwarty.konto} nie ma terminu płatności.")
        naleznosc = otwarty.kwota if otwarty.strona is Strona.WN else None
        wiersze.append(
            WierszRozrachunku(
                id=otwarty.id,
                konto=otwarty.konto,
                strona=otwarty.strona,
                kontrahent=wiersz.kontrahent,
                numer_dowodu=wiersz.numer_dowodu,
                termin=otwarty.termin,
                waluta=otwarty.waluta,
                kwota_waluty=otwarty.kwota_waluty,
                naleznosc=naleznosc,
                zobowiazanie=None if naleznosc is not None else otwarty.kwota,
                dni_po_terminie=None if otwarty.termin is None else max(0, (p.dzien - otwarty.termin).days),
            )
        )
    naleznosci = sum((o.kwota for _, o in otwarte if o.strona is Strona.WN), Decimal("0"))
    zobowiazania = sum((o.kwota for _, o in otwarte if o.strona is Strona.MA), Decimal("0"))
    return ListaRozrachunkow(
        wiersze=tuple(wiersze), naleznosci=naleznosci, zobowiazania=zobowiazania, uwagi=tuple(uwagi)
    )


def rozrachunki_z_wplatami(k: Kontekst, do: date) -> tuple[RozrachunekZWplatami, ...]:
    wszystkie = baza_rozrachunki.rozliczenia_wszystkie(k.conn)
    wynik: list[RozrachunekZWplatami] = []
    for wiersz in baza_rozrachunki.komplet(k.conn, do):
        if wiersz.stornowany_dzien is not None and wiersz.stornowany_dzien <= do:
            continue
        bilans = wiersz.zrodlo == "BILANS_OTWARCIA"
        wplaty = tuple(
            WplataRozrachunku(id=r.id, dzien=r.dzien, kwota=z_groszy(r.kwota_gr))
            for r in _dla_rozrachunku(wszystkie, wiersz.id)
            if r.dzien <= do
        )
        wynik.append(
            RozrachunekZWplatami(
                id=wiersz.id,
                strona=wiersz.strona,
                kontrahent_id=wiersz.kontrahent_id,
                numer_dokumentu=None if bilans else wiersz.numer_dowodu,
                data_dokumentu=None if bilans else (wiersz.data_dowodu or wiersz.data_operacji),
                termin=wiersz.termin,
                kwota=z_groszy(abs(wiersz.kwota_gr)),
                kwota_ujeta=None if bilans else z_groszy(wiersz.ujeta_gr),
                wplaty=wplaty,
            )
        )
    return tuple(wynik)


def pokaz_kandydatow(k: Kontekst, p: PokazKandydatow) -> ListaKandydatow:
    return ListaKandydatow(wiersze=kandydaci(k, p.rozrachunek_id))


def kandydaci(k: Kontekst, rozrachunek_id: int) -> tuple[KandydatRozliczenia, ...]:
    rozrachunek = _czynny_rozrachunek(k, rozrachunek_id)
    zapis_rozrachunku = _zapis_rozrachunku(k, rozrachunek)
    wartosc_rozrachunku = _wartosc(zapis_rozrachunku)
    wszystkie = baza_rozrachunki.rozliczenia_wszystkie(k.conn)
    wynik: list[KandydatRozliczenia] = []
    for zapis in baza_rozrachunki.zapisy_konta(k.conn, zapis_rozrachunku.konto_id):
        if zapis.id == zapis_rozrachunku.id or not zapis.zatwierdzono or zapis.numer is None:
            continue
        if zapis.rodzaj_zapisu == "storno" or zapis.stornowany_dzien is not None:
            continue
        wartosc = _wartosc(zapis)
        if wartosc * wartosc_rozrachunku >= 0:
            continue
        wolna_gr = _reszta_gr(wartosc, _dla_zapisu(wszystkie, zapis.id))
        if wolna_gr <= 0:
            continue
        wynik.append(
            KandydatRozliczenia(
                zapis_id=zapis.id,
                numer_dekretu=zapis.numer,
                dzien=zapis.data_ujecia,
                opis=zapis.opis,
                wolna_kwota=z_groszy(wolna_gr),
            )
        )
    return tuple(sorted(wynik, key=lambda kandydat: (kandydat.dzien, kandydat.zapis_id)))


def roznice_rozrachunkow(k: Kontekst, dzien: date) -> tuple[RoznicaRozrachunkow, ...]:
    wymagaj_ksiag(k, dzien)
    konta = sorted({wiersz.konto_numer for wiersz in baza_rozrachunki.komplet(k.conn, dzien)})
    salda = dict(baza_rozrachunki.saldo_kont_do(k.conn, dzien))
    otwarte: dict[str, Decimal] = {}
    for _, otwarty in _otwarte(k, dzien):
        znak = Decimal(1) if otwarty.strona is Strona.WN else Decimal(-1)
        otwarte[otwarty.konto] = otwarte.get(otwarty.konto, Decimal("0")) + znak * otwarty.kwota
    wynik: list[RoznicaRozrachunkow] = []
    for konto in konta:
        saldo = z_groszy(salda.get(konto, 0))
        suma = otwarte.get(konto, Decimal("0"))
        if saldo != suma:
            wynik.append(RoznicaRozrachunkow(konto=konto, saldo=saldo, otwarte=suma))
    return tuple(wynik)


def przed_stornem_w_transakcji(k: Kontekst, dekret_id: int, dzien: date) -> None:
    # Storno dekretu idzie po cofnięciu jego rozliczeń. Gdy rozrachunek ma zapłatę z innego dekretu, storno odmawia.
    zapisy = baza_rozrachunki.zapisy_dekretu(k.conn, dekret_id)
    id_zapisow = {zapis.id for zapis in zapisy}
    wszystkie = baza_rozrachunki.rozliczenia_wszystkie(k.conn)
    rozrachunki_dekretu = [
        rozrachunek
        for zapis in zapisy
        if (rozrachunek := baza_rozrachunki.rozrachunek_dla_zapisu(k.conn, zapis.id)) is not None
    ]
    for rozrachunek in rozrachunki_dekretu:
        if any(r.zapis_id not in id_zapisow for r in _czynne_rozrachunku(wszystkie, rozrachunek.id)):
            raise Odmowa(
                "ksiegi.rozrachunek_rozliczony",
                "Rozrachunek tego dekretu ma już zapłatę.",
                "Najpierw cofnij zapłatę.",
                pole="dekret_id",
            )
    for rozliczenie in _czynne(wszystkie):
        if rozliczenie.zapis_id in id_zapisow:
            _storno(k, rozliczenie, dzien, f"Storno dekretu nr {dekret_id}, który rozliczał.")
    for rozrachunek in rozrachunki_dekretu:
        baza_rozrachunki.oznacz_wycofany(k.conn, rozrachunek.id, k.zegar.teraz())


def _otwarte(k: Kontekst, dzien: date) -> tuple[tuple[KompletRow, OtwartyRozrachunek], ...]:
    wszystkie = baza_rozrachunki.rozliczenia_wszystkie(k.conn)
    wynik: list[tuple[KompletRow, OtwartyRozrachunek]] = []
    for wiersz in baza_rozrachunki.komplet(k.conn, dzien):
        # Storno dekretu z dniem do `dzien` zamyka rozrachunek, a późniejsze storno go jeszcze nie zamyka.
        if wiersz.stornowany_dzien is not None and wiersz.stornowany_dzien <= dzien:
            continue
        rozliczenia = [r for r in _dla_rozrachunku(wszystkie, wiersz.id) if r.dzien <= dzien]
        wartosc = _wartosc_komplet(wiersz)
        reszta_gr = _reszta_gr(wartosc, rozliczenia)
        if reszta_gr == 0:
            continue
        reszta_wal = None
        if wiersz.waluta is not None:
            reszta_wal = _reszta_wal(wiersz.kwota_wal, rozliczenia)
        wynik.append(
            (
                wiersz,
                OtwartyRozrachunek(
                    id=wiersz.id,
                    konto=wiersz.konto_numer,
                    strona=Strona.WN if wartosc > 0 else Strona.MA,
                    kontrahent_id=wiersz.kontrahent_id,
                    dokument_id=wiersz.dokument_id,
                    termin=wiersz.termin,
                    waluta=wiersz.waluta or "PLN",
                    kwota_waluty=reszta_wal,
                    kwota=z_groszy(abs(reszta_gr)),
                ),
            )
        )
    return tuple(wynik)


def _storno(k: Kontekst, rozliczenie: RozliczenieRow, dzien: date, powod: str) -> int:
    storno_id = stornuj(
        k.conn,
        _TABELA_ROZLICZENIE,
        rozliczenie.id,
        naglowek={"dzien": dzien.isoformat()},
        powod=powod,
        teraz=k.zegar.teraz(),
    )
    dziennik.zapisz(k, "ksiegi.rozliczenie_cofnij", _TABELA_ROZLICZENIE, storno_id, rozliczenie, None, powod=powod)
    return storno_id


def _czynny_rozrachunek(k: Kontekst, rozrachunek_id: int) -> baza_rozrachunki.RozrachunekRow:
    rozrachunek = baza_rozrachunki.rozrachunek(k.conn, rozrachunek_id)
    if rozrachunek is None or rozrachunek.wycofany:
        raise Odmowa(
            "ksiegi.brak_rozrachunku",
            "Nie ma takiego czynnego rozrachunku.",
            "Wybierz rozrachunek z listy.",
            pole="rozrachunek_id",
        )
    return rozrachunek


def _zapis_rozrachunku(k: Kontekst, rozrachunek: baza_rozrachunki.RozrachunekRow) -> ZapisRozrachunkowy:
    zapis = baza_rozrachunki.zapis(k.conn, rozrachunek.zapis_id)
    if zapis is None:
        raise Odmowa(
            "ksiegi.brak_rozrachunku",
            "Nie ma takiego czynnego rozrachunku.",
            "Wybierz rozrachunek z listy.",
            pole="rozrachunek_id",
        )
    return zapis


def _analityka_zespolu_2(numer: str) -> bool:
    return numer.startswith("2") and "." in numer


def _bilansowy_rozrachunkowy(numer: str) -> bool:
    return _analityka_zespolu_2(numer) and numer.split(".", 1)[0] in _SYNTETYKI_BILANSU


def _wartosc(zapis: ZapisRozrachunkowy) -> int:
    # Wn dodatnio, Ma ujemnie, a storno zapisu ma już ujemną kwotę w groszach.
    return zapis.kwota_gr if zapis.strona is Strona.WN else -zapis.kwota_gr


def _wartosc_komplet(wiersz: KompletRow) -> int:
    return wiersz.kwota_gr if wiersz.strona is Strona.WN else -wiersz.kwota_gr


def _znak(zapis: ZapisRozrachunkowy) -> int:
    return 1 if _wartosc(zapis) > 0 else -1


def _reszta_gr(wartosc: int, rozliczenia: Iterable[RozliczenieRow]) -> int:
    # Rozliczenia z dodatnią kwotą zdejmują część, a ich storna z ujemną ją oddają.
    return abs(wartosc) - sum(r.kwota_gr for r in rozliczenia)


def _reszta_wal(kwota_wal: Decimal | None, rozliczenia: Iterable[RozliczenieRow]) -> Decimal:
    return abs(kwota_wal or Decimal("0")) - sum((r.kwota_wal or Decimal("0") for r in rozliczenia), Decimal("0"))


def _dla_rozrachunku(wszystkie: tuple[RozliczenieRow, ...], rozrachunek_id: int) -> list[RozliczenieRow]:
    return [r for r in wszystkie if r.rozrachunek_id == rozrachunek_id]


def _dla_zapisu(wszystkie: tuple[RozliczenieRow, ...], zapis_id: int) -> list[RozliczenieRow]:
    return [r for r in wszystkie if r.zapis_id == zapis_id]


def _czynne(wszystkie: tuple[RozliczenieRow, ...]) -> list[RozliczenieRow]:
    # Czynne rozliczenie to pierwotny wiersz bez storna. Jego storno ma ten sam `koryguje_id`.
    stornowane = {r.koryguje_id for r in wszystkie if r.rodzaj_zapisu == "storno"}
    return [r for r in wszystkie if r.rodzaj_zapisu == "pierwotny" and r.id not in stornowane]


def _czynne_rozrachunku(wszystkie: tuple[RozliczenieRow, ...], rozrachunek_id: int) -> list[RozliczenieRow]:
    return [r for r in _czynne(wszystkie) if r.rozrachunek_id == rozrachunek_id]


def _termin_zly(data_operacji: date) -> Odmowa:
    return Odmowa(
        "ksiegi.rozrachunek_termin_zly",
        "Termin płatności jest wcześniejszy niż dzień operacji.",
        f"Podaj termin od {data_operacji:%d.%m.%Y}.",
        pole="termin",
    )


def _inne_konto() -> Odmowa:
    return Odmowa(
        "ksiegi.rozliczenie_inne_konto",
        "Ten zapis nie zmniejsza tego rozrachunku.",
        "Wybierz zapis z tego samego konta i przeciwnej strony.",
        pole="zapis_id",
    )


def _ponad_reszte(limit_gr: int) -> Odmowa:
    return Odmowa(
        "ksiegi.rozliczenie_ponad_reszte",
        f"Do rozliczenia zostało {kwota_tekst(z_groszy(limit_gr))}.",
        "Zmniejsz kwotę; nadwyżkę rozlicz osobno.",
        pole="kwota",
    )


def _iso(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()
