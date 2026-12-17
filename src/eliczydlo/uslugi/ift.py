"""Zestawienie IFT-1R i IFT-2R za rok: wypłaty nierezydentom do przepisania we wzorze i pytanie o wypłaty
bez wpisanej rezydencji. Jedna usługa dla CLI, okna i strony; skrzynka czyta ten sam podział.

Wypłaty to dywidendy, zaliczki i odsetki wspólników oraz zlecenie i dzieło z zatwierdzonych list płac.
Podział idzie po rezydencji z kartoteki (`uslugi.rezydencja`): osoba fizyczna nierezydent to IFT-1R
(art. 42 ust. 2 pkt 2 PIT), osoba prawna nierezydent to IFT-2R (CIT), rezydent Polski nie wchodzi nigdzie.
Wypłata bez rezydencji nie jest zgadywana, tylko trafia do pytania.

Zlecenie i dzieło wypłacane nierezydentowi przez spółkę podlegają ryczałtowi 20 % przychodu (art. 29 ust. 1
pkt 1 PIT), a nie zaliczce z listy płac, którą lista liczy jak dla rezydenta. Rezydencję osoby z listy czyta się
po numerze z kartoteki płacowej, bo nazwa nie jest jednoznaczna."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.core.config import Konfiguracja
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import dywidenda as uslugi_dywidenda
from eliczydlo.uslugi import rezydencja as uslugi_rezydencja

#: Rodzaje wypłat z umów cywilnoprawnych w zestawieniu (kolumna „rodzaj”).
RODZAJ_ZLECENIE = "zlecenie"
RODZAJ_DZIELO = "dzielo"
_RODZAJE_CYWILNE = (RODZAJ_ZLECENIE, RODZAJ_DZIELO)
_RODZAJ_UMOWY = {"umowa_zlecenia": RODZAJ_ZLECENIE, "umowa_o_dzielo": RODZAJ_DZIELO}


@dataclass(frozen=True)
class ZestawienieIft:
    """Wypłaty roku podzielone według formularza. Wypłaty rezydentów Polski nie występują."""

    rok: int
    ift1r: tuple[uslugi_dywidenda.WyplataWspolnika, ...]
    ift2r: tuple[uslugi_dywidenda.WyplataWspolnika, ...]
    bez_rezydencji: tuple[uslugi_dywidenda.WyplataWspolnika, ...]


def _zl(kwota: Decimal) -> Decimal:
    """Kwota w złotych do wiersza: co do grosza, bez zer po przecinku."""
    return Decimal(int((kwota * 100).to_integral_value(rounding=ROUND_HALF_UP))) / 100


def _wyplaty_umow_cywilnych(conn: sqlite3.Connection, rok: int) -> tuple[uslugi_dywidenda.WyplataWspolnika, ...]:
    """Zlecenie i dzieło z zatwierdzonych list roku, po dacie wypłaty. Kwota to brutto pozycji; podatek to
    ryczałt z art. 29 ust. 1 pkt 1 PIT, który dotyczy tylko nierezydenta, więc przy braku rezydencji to pytanie."""
    wiersze = conn.execute(
        "SELECT u.rodzaj, ub.id, ub.imie, ub.nazwisko, l.data_wyplaty, p.brutto "
        "FROM pozycja_listy_plac p "
        "JOIN lista_plac l ON l.id = p.lista_plac_id "
        "JOIN umowa_placowa u ON u.id = p.umowa_placowa_id "
        "JOIN ubezpieczony ub ON ub.id = u.ubezpieczony_id "
        "WHERE l.status = 'zatwierdzona' AND u.rodzaj IN ('umowa_zlecenia', 'umowa_o_dzielo') "
        "AND substr(l.data_wyplaty, 1, 4) = ? "
        "ORDER BY l.data_wyplaty, ub.nazwisko, ub.imie",
        (str(rok),),
    ).fetchall()
    wyplaty: list[uslugi_dywidenda.WyplataWspolnika] = []
    for rodzaj_umowy, ubezpieczony_id, imie, nazwisko, data_wyplaty, brutto in wiersze:
        data = date.fromisoformat(str(data_wyplaty))
        kwota = Decimal(str(brutto))
        stawka = rejestr_regul.wartosc(rejestr_regul.ART29_RYCZALT_NIEREZYDENT_STAWKA, data)
        wyplaty.append(
            uslugi_dywidenda.WyplataWspolnika(
                rodzaj=_RODZAJ_UMOWY[str(rodzaj_umowy)],
                wspolnik=f"{imie} {nazwisko}",
                data_wyplaty=data,
                kwota=_zl(kwota),
                pit=_zl(kwota * stawka),
                rezydencja=uslugi_rezydencja.dla_ubezpieczonego(conn, int(ubezpieczony_id)),
            )
        )
    return tuple(wyplaty)


def zestawienie(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> ZestawienieIft:
    wyplaty = sorted(
        (*uslugi_dywidenda.wyplaty_wspolnikow(cfg, conn, rok), *_wyplaty_umow_cywilnych(conn, rok)),
        key=lambda w: (w.data_wyplaty, w.wspolnik, w.rodzaj),
    )
    ift1r: list[uslugi_dywidenda.WyplataWspolnika] = []
    ift2r: list[uslugi_dywidenda.WyplataWspolnika] = []
    bez: list[uslugi_dywidenda.WyplataWspolnika] = []
    for wyplata in wyplaty:
        rezydencja = wyplata.rezydencja
        if rezydencja is None:
            bez.append(wyplata)
        elif not rezydencja.nierezydent:
            continue
        elif rezydencja.osoba == "fizyczna":
            ift1r.append(wyplata)
        else:
            ift2r.append(wyplata)
    return ZestawienieIft(rok=rok, ift1r=tuple(ift1r), ift2r=tuple(ift2r), bez_rezydencji=tuple(bez))


def _wiersz_nierezydenta(wyplata: uslugi_dywidenda.WyplataWspolnika) -> str:
    rezydencja = wyplata.rezydencja
    assert rezydencja is not None, "wiersz nierezydenta bez rezydencji"
    return (
        f"  {wyplata.data_wyplaty.isoformat()}  {wyplata.rodzaj:<9} {wyplata.wspolnik}  kraj {rezydencja.kraj}  "
        f"kwota {wyplata.kwota} zł  podatek {wyplata.pit} zł  {uslugi_rezydencja.opis_certyfikatu(rezydencja)}"
    )


def _wiersz_bez_rezydencji(wyplata: uslugi_dywidenda.WyplataWspolnika) -> str:
    if wyplata.rodzaj in _RODZAJE_CYWILNE:
        # Podatek 20 % należy się tylko, gdy odbiorca okaże się nierezydentem, więc tekst mówi o tym wprost.
        podatek = f"podatek 20 % przy nierezydencie {wyplata.pit} zł"
    else:
        podatek = f"podatek {wyplata.pit} zł"
    return (
        f"  {wyplata.data_wyplaty.isoformat()}  {wyplata.rodzaj:<9} {wyplata.wspolnik}  kwota {wyplata.kwota} zł  "
        f"{podatek}"
    )


def linie_zestawienia(zestawienie: ZestawienieIft) -> tuple[str, ...]:
    """Zestawienie do przepisania we wzorach IFT: wiersze wypłat nierezydentów i pytanie o wypłaty bez
    rezydencji. Ten sam tekst pokazuje CLI, okno i strona. Kwoty pochodzą z wypłat, bez obliczeń w kliencie."""
    rok = zestawienie.rok
    if not (zestawienie.ift1r or zestawienie.ift2r or zestawienie.bez_rezydencji):
        return (
            f"W {rok} r. nie ma wypłat nierezydentom ani wypłat bez wpisanej rezydencji: IFT nie dotyczą tych wypłat.",
        )
    linie: list[str] = []
    if zestawienie.ift1r:
        linie.append(
            f"IFT-1R za {rok} r. (osoba fizyczna nierezydent, art. 42 ust. 2 pkt 2 PIT), do końca lutego; "
            "kwoty do przepisania:"
        )
        linie.extend(_wiersz_nierezydenta(w) for w in zestawienie.ift1r)
    if zestawienie.ift2r:
        linie.append(
            f"IFT-2R za {rok} r. (osoba prawna nierezydent, art. 26 ust. 3 pkt 2 i ust. 3a CIT), do końca marca "
            "roku następnego; kwoty do przepisania:"
        )
        linie.extend(_wiersz_nierezydenta(w) for w in zestawienie.ift2r)
    if zestawienie.bez_rezydencji:
        linie.append(f"Wypłaty bez wpisanej rezydencji w {rok} r. (wpisz: place rezydencja ustaw):")
        linie.extend(_wiersz_bez_rezydencji(w) for w in zestawienie.bez_rezydencji)
    return tuple(linie)
