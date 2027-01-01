"""Zapłaty faktury z czterech starych źródeł i ich łączenie przed przeniesieniem.

Zapłata pochodzi z dopasowania wprost na wyciągu, z przydziału rozdzielonej wpłaty, z ręcznego
wpisu metody kasowej VAT albo z gotówki bez rachunku. Dwa wpisy z tego samego dnia i z tą samą
kwotą mogą być jedną wpłatą zapisaną dwa razy, więc łączy je program albo pyta użytkownika.
Dwa wiersze z wyciągu to dwie różne pozycje wyciągu, więc to dwie wpłaty i nigdy się nie łączą.
"""

from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.przeniesienie import wartosci as odczyt
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.przeniesienie.wartosci import wiersz_starej
from eliczydlo.przeniesienie.zrodlo import Zrodlo

_WALUTA = "PLN"
_PREFIKS_WYBORU = "zaplat_"
# Rachunek bez waluty w kartotece to zła wartość wiersza, bo bez niej nie wiadomo, czy kwota jest w złotych.
KOD_BRAK_WALUTY = "przeniesienie.rachunek_bez_waluty"
# Zapłata w walucie obcej nie ma złotych w starej bazie, więc zostaje bez kwoty w złotych.
KOD_BEZ_ZLOTYCH = "przeniesienie.zaplata_bez_zlotych"


class Strona(Enum):
    """Po której stronie faktury leży zapłata. Od tego zależy znak kwoty przy wyciągu."""

    SPRZEDAZ = auto()
    ZAKUP = auto()


class ZrodloZaplaty(Enum):
    WYCIAG = auto()
    PRZYDZIAL = auto()
    BEZ_RACHUNKU = auto()
    VAT_KASOWY = auto()


# Kolejność, w jakiej wiersze zakładają i dopinają zapłaty. Wpis ręczny idzie ostatni, bo niesie samą kwotę.
_KOLEJNOSC_ZRODEL = (
    ZrodloZaplaty.WYCIAG,
    ZrodloZaplaty.PRZYDZIAL,
    ZrodloZaplaty.BEZ_RACHUNKU,
    ZrodloZaplaty.VAT_KASOWY,
)


@dataclass(frozen=True, slots=True)
class StaraZaplata:
    zrodlo: Pochodzenie
    rodzaj: ZrodloZaplaty
    data: date
    kwota_gr: int | None
    waluta: str
    kwota_wal: Decimal | None


@dataclass(frozen=True, slots=True)
class Polaczenie:
    zaplaty: tuple[tuple[StaraZaplata, ...], ...]
    niejasne: tuple[tuple[StaraZaplata, ...], ...]


def zbierz(c: Cel, z: Zrodlo, strona: Strona, faktura_id: int) -> tuple[StaraZaplata, ...]:
    """Zapłaty brutto faktury z czterech źródeł, w kolejności tabel.

    Kwota jest wyrażona jako skutek dla faktury: przy sprzedaży wpływ jest dodatni, a przy zakupie
    wydatek jest dodatni, więc zwrot od dostawcy daje kwotę ujemną. Sprzedaż nie ma zapłat bez
    rachunku, bo stary program nie zapisywał ich dla tej strony.

    Zła wartość wiersza to odmowa tego wiersza w `c`, a zapłata w walucie obcej bez złotych to
    ostrzeżenie w `c`. Wiersz z odmową nie trafia do wyniku.
    """
    sprzedaz = strona is Strona.SPRZEDAZ
    klucz = "faktura_sprzedazy_id" if sprzedaz else "faktura_zakupu_id"
    pozycje = list(z.wiersze("wyciag_pozycja"))
    po_id = {str(p["id"]): p for p in pozycje}
    zaplaty: list[StaraZaplata] = []

    for p in pozycje:
        if p[klucz] == faktura_id:
            with wiersz_starej(c, "wyciag_pozycja", p["id"]):
                zaplaty.append(
                    _z_wyciagu(
                        c,
                        z,
                        p,
                        Pochodzenie("wyciag_pozycja", str(p["id"])),
                        ZrodloZaplaty.WYCIAG,
                        _grosze("kwota", p["kwota"]),
                        sprzedaz,
                    )
                )

    # Przydział rozdziela pozycję wyciągu. Jego błąd zgłasza własna tabela, a pozycja zgłasza swą (zob. `_przydzial`).
    przypisanie = "wyciag_pozycja_przypisanie" if sprzedaz else "wyciag_pozycja_przypisanie_zakup"
    for a in z.wiersze(przypisanie):
        if a[klucz] == faktura_id:
            zapl = _przydzial(c, z, a, po_id[str(a["pozycja_id"])], przypisanie, sprzedaz)
            if zapl is not None:
                zaplaty.append(zapl)

    if not sprzedaz:
        for b in z.wiersze("zaplata_bez_rachunku"):
            if b["faktura_zakupu_id"] == faktura_id:
                with wiersz_starej(c, "zaplata_bez_rachunku", b["id"]):
                    zaplaty.append(
                        _zlotowa(
                            Pochodzenie("zaplata_bez_rachunku", str(b["id"])),
                            ZrodloZaplaty.BEZ_RACHUNKU,
                            odczyt.data("data", b["data"]),
                            _grosze("kwota", b["kwota"]),
                        )
                    )

    # Wpis ręczny jest dodatni niezależnie od strony, bo zapisuje samą kwotę zapłaty.
    vat = "vat_kasowy_zaplata" if sprzedaz else "vat_kasowy_zaplata_zakup"
    for v in z.wiersze(vat):
        if v[klucz] == faktura_id:
            with wiersz_starej(c, vat, v["id"]):
                zaplaty.append(
                    _zlotowa(
                        Pochodzenie(vat, str(v["id"])),
                        ZrodloZaplaty.VAT_KASOWY,
                        odczyt.data("data_zaplaty", v["data_zaplaty"]),
                        _grosze("kwota_brutto", v["kwota_brutto"]),
                    )
                )

    return tuple(zaplaty)


def polacz(
    zaplaty: tuple[StaraZaplata, ...],
    brutto_gr: int,
    pytaj: Callable[[tuple[StaraZaplata, ...], tuple[str, ...]], str | None],
) -> Polaczenie:
    """Grupuje wiersze jednej faktury w zapłaty.

    Grupa to wiersze z tą samą datą i kwotą, w których są co najmniej dwa różne źródła łączenia (`_grupa`).
    Dwa wiersze z wyciągu nigdy nie są jedną zapłatą, bo to dwie różne pozycje wyciągu, nawet przy tej samej
    dacie i kwocie. Pytanie pada więc tylko wtedy, gdy w grupie jest wiersz spoza wyciągu. Wiersz spoza grupy to
    osobna zapłata. Jedyną grupę z dwóch wierszy program łączy sam, gdy suma zapłat przekracza brutto co do
    wartości bezwzględnej, a po odjęciu jednego z dubli mieści się w nim. We wszystkich innych przypadkach grupę
    pyta `pytaj` o liczbę zapłat. Najmniejsza liczba to największa liczba wierszy jednego źródła łączenia,
    bo każdy z nich to osobna zapłata. Odpowiedź `None` trafia do `niejasne`. Zapłata bez kwoty w złotych
    (rachunek w walucie obcej) wraca w `zaplaty` jako osobna grupa z jednym wierszem. Nie bierze udziału w łączeniu
    ani w sumie, bo nie ma złotych, z którymi dałoby się ją porównać.
    """
    ze_kwota = tuple(z for z in zaplaty if z.kwota_gr is not None)
    klastry = _klastry(zaplaty)
    grupy = [k for k in klastry if len({_grupa(w) for w in k}) > 1]
    laczenie_samo = len(grupy) == 1 and len(grupy[0]) == 2 and _miesci_sie_po_polaczeniu(ze_kwota, grupy[0], brutto_gr)

    wynik: list[tuple[StaraZaplata, ...]] = []
    niejasne: list[tuple[StaraZaplata, ...]] = []
    for klaster in klastry:
        if len({_grupa(w) for w in klaster}) == 1:
            wynik.extend((w,) for w in klaster)
        elif laczenie_samo and klaster is grupy[0]:
            wynik.extend(_podzial(klaster, 1))
        else:
            najmniej_zaplat = max(Counter(_grupa(w) for w in klaster).values())
            opcje = tuple(f"{_PREFIKS_WYBORU}{n}" for n in range(najmniej_zaplat, len(klaster) + 1))
            odpowiedz = pytaj(tuple(klaster), opcje)
            if odpowiedz is None:
                niejasne.append(tuple(klaster))
            else:
                wynik.extend(_podzial(klaster, _liczba_zaplat(odpowiedz, opcje)))

    return Polaczenie(zaplaty=tuple(wynik), niejasne=tuple(niejasne))


def _z_wyciagu(
    c: Cel,
    z: Zrodlo,
    pozycja: Mapping[str, object],
    zrodlo: Pochodzenie,
    rodzaj: ZrodloZaplaty,
    kwota_grosze: int,
    sprzedaz: bool,
) -> StaraZaplata:
    """Zapłata z pozycji wyciągu. Kwota jest w walucie rachunku, więc złote są tylko dla rachunku w PLN."""
    data = odczyt.data("data_waluty", pozycja["data_waluty"])
    waluta = _waluta_rachunku(z, pozycja["rachunek_wlasny"])
    skutek = _skutek(kwota_grosze, sprzedaz)
    if waluta == _WALUTA:
        return _zlotowa(zrodlo, rodzaj, data, skutek)

    kwota_wal = Decimal(skutek).scaleb(-2)
    # Stara baza nie trzyma złotych brutto dla płatności w walucie, więc kwota w złotych zostaje pusta.
    c.ostrzezenie(
        kod=KOD_BEZ_ZLOTYCH,
        tabela=zrodlo.stara_tabela,
        liczba=1,
        opis=(
            f"Wiersz {zrodlo.stara_tabela} nr {zrodlo.stare_id}: zapłata {kwota_wal} {waluta} z rachunku "
            "w walucie obcej. W starej bazie nie ma złotych, więc zapłata nie łączy się sama."
        ),
    )
    return StaraZaplata(zrodlo=zrodlo, rodzaj=rodzaj, data=data, kwota_gr=None, waluta=waluta, kwota_wal=kwota_wal)


def _przydzial(
    c: Cel,
    z: Zrodlo,
    a: Mapping[str, object],
    pozycja: Mapping[str, object],
    przypisanie: str,
    sprzedaz: bool,
) -> StaraZaplata | None:
    """Zapłata z przydziału rozdzielonej pozycji wyciągu. Zły wiersz zgłasza odmowę i daje `None`.

    Kwota przydziału to jego własny wiersz, więc jego błąd idzie do tabeli przydziału. Dane pozycji i jej
    znak to wiersz wyciągu, więc ich błąd idzie do `wyciag_pozycja`. Przydział sam nie ma znaku, bo kwota w
    tabeli jest zawsze dodatnia, a znak bierze się ze znaku pozycji.
    """
    wynik: list[StaraZaplata] = []
    with wiersz_starej(c, przypisanie, a["id"]):
        kwota = odczyt.calkowita("kwota_grosze", a["kwota_grosze"])
        with wiersz_starej(c, "wyciag_pozycja", pozycja["id"]):
            znak = 1 if _grosze("kwota", pozycja["kwota"]) >= 0 else -1
            wynik.append(
                _z_wyciagu(
                    c,
                    z,
                    pozycja,
                    Pochodzenie(przypisanie, str(a["id"])),
                    ZrodloZaplaty.PRZYDZIAL,
                    znak * kwota,
                    sprzedaz,
                )
            )
    return wynik[0] if wynik else None


def _waluta_rachunku(z: Zrodlo, rachunek: object) -> str:
    """Waluta rachunku własnego z kartoteki. Program nie zgaduje złotych, więc brak waluty to zła wartość."""
    klucz = odczyt.rachunek_wlasny("rachunek_wlasny", rachunek)
    for r in z.wiersze("rachunek_bankowy"):
        if odczyt.klucz_rachunku(odczyt.tekst(r["iban"])) == klucz:
            waluta = odczyt.tekst(r["waluta"])
            if waluta:
                return waluta
            break
    raise odczyt.ZlaWartosc("rachunek_wlasny", rachunek, "rachunek z walutą w kartotece", kod=KOD_BRAK_WALUTY)


def _zlotowa(zrodlo: Pochodzenie, rodzaj: ZrodloZaplaty, data: date, kwota_gr: int) -> StaraZaplata:
    return StaraZaplata(zrodlo=zrodlo, rodzaj=rodzaj, data=data, kwota_gr=kwota_gr, waluta=_WALUTA, kwota_wal=None)


def _skutek(kwota_wyciagu: int, sprzedaz: bool) -> int:
    """Przy zakupie wypływ z wyciągu jest wydatkiem, więc znak się odwraca."""
    return kwota_wyciagu if sprzedaz else -kwota_wyciagu


def _grosze(pole: str, wartosc: object) -> int:
    """Kwota zapłaty w groszach. Kolumna kwoty jest NOT NULL, więc brak kwoty to zła wartość wiersza."""
    grosze = odczyt.kwota_gr_lub_brak(pole, wartosc)
    if grosze is None:
        raise odczyt.ZlaWartosc(pole, wartosc, "kwota w złotych")
    return grosze


def _grupa(w: StaraZaplata) -> ZrodloZaplaty:
    """Źródło, które decyduje o łączeniu. Pozycja wyciągu i przydział to różne pozycje, więc oba wiersze z wyciągu
    mają wspólną grupę: nigdy nie łączą się ze sobą i każdy jest osobną wpłatą."""
    return ZrodloZaplaty.WYCIAG if w.rodzaj is ZrodloZaplaty.PRZYDZIAL else w.rodzaj


def _klastry(zaplaty: tuple[StaraZaplata, ...]) -> list[list[StaraZaplata]]:
    """Wiersze o tym samym dniu i tej samej kwocie. Wiersz bez kwoty w złotych stoi sam, bo nie ma z czym go
    porównać."""
    klastry: list[list[StaraZaplata]] = []
    for z in zaplaty:
        if z.kwota_gr is None:
            klastry.append([z])
            continue
        for k in klastry:
            if k[0].data == z.data and k[0].kwota_gr == z.kwota_gr:
                k.append(z)
                break
        else:
            klastry.append([z])
    return klastry


def _miesci_sie_po_polaczeniu(zaplaty: tuple[StaraZaplata, ...], para: list[StaraZaplata], brutto_gr: int) -> bool:
    """Suma zapłat przekracza brutto co do wartości bezwzględnej, a bez jednego z dubli już się w nim mieści.

    Brutto korekty jest ujemne, więc porównuje się wartości bezwzględne. Oba wiersze pary mają tę samą kwotę.
    """
    suma = sum(z.kwota_gr or 0 for z in zaplaty)
    jeden = para[0].kwota_gr or 0
    return abs(suma) > abs(brutto_gr) and abs(suma - jeden) <= abs(brutto_gr)


def _podzial(wiersze: list[StaraZaplata], n: int) -> tuple[tuple[StaraZaplata, ...], ...]:
    """Dzieli wiersze grupy na `n` zapłat.

    Pierwsze `n` wierszy zakłada zapłaty, a każdy następny dopina się do pierwszej zapłaty bez wiersza
    z tej samej grupy (`_grupa`). Kolejność jest stała, więc każdy wybór `n` daje dokładnie jeden podział.
    """
    kolejne = sorted(wiersze, key=_klucz_kolejnosci)
    zaplaty: list[list[StaraZaplata]] = [[w] for w in kolejne[:n]]
    for w in kolejne[n:]:
        przyjmujaca = next((g for g in zaplaty if all(_grupa(x) is not _grupa(w) for x in g)), None)
        if przyjmujaca is None:
            raise ValueError("Za mało zapłat na wiersze jednego źródła.")
        przyjmujaca.append(w)
    return tuple(tuple(g) for g in zaplaty)


def _klucz_kolejnosci(w: StaraZaplata) -> tuple[int, int]:
    return _KOLEJNOSC_ZRODEL.index(w.rodzaj), int(w.zrodlo.stare_id)


def _liczba_zaplat(odpowiedz: str, opcje: tuple[str, ...]) -> int:
    if odpowiedz not in opcje:
        raise ValueError(f"Odpowiedź {odpowiedz!r} nie jest wśród wyborów {opcje}.")
    return int(odpowiedz.removeprefix(_PREFIKS_WYBORU))
