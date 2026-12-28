"""Zakupy paczki miesiąca: pozycje z faktur zakupu z KSeF i ich zapis przez `kpir zaksieguj zakup`.

Grupę wyznacza jedna kolejność punktów: korekta i zaliczki najpierw, potem reguła sprzedawcy, na końcu historia
sprzedawcy i pytanie. Skutek liczy `wykonaj`, czyli ta sama usługa, która księguje.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import KpirError, NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.ksef import widok as ksef_widok
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import reguly as kpir_reguly
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.rejestr_vat.model import PodstawaCzesciowego, PrawoDoOdliczenia
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import ksef as uslugi_ksef
from eliczydlo.uslugi import zamkniecie_okresu
from eliczydlo.uslugi.decyzje_paczki import DecyzjaPaczki
from eliczydlo.uslugi.propozycje import model

RODZAJ = "zakup"
OPERACJA = "kpir zaksieguj zakup"
OPERACJA_POMIN = "ksef pomin"

#: Wartości z argumentów paczki wracają do typów `Literal`. Nieznany napis to odmowa, nie domyślne prawo.
_ODLICZENIA: dict[str, PrawoDoOdliczenia] = {"pelne": "pelne", "czesciowe": "czesciowe", "brak": "brak"}
_PODSTAWY: dict[str, PodstawaCzesciowego] = {
    "art90": "art90",
    "szacunek_ust8": "szacunek_ust8",
    "pojazd_86a": "pojazd_86a",
    "prewspolczynnik_86_2a": "prewspolczynnik_86_2a",
}

_OKNO = model.Wariant(
    kod="okno",
    etykieta="Otwórz pełne okno księgowania",
    operacja="",
    argumenty=(),
    skutek=None,
    otworz="faktury_zakup",
    odmowa=None,
)
_PYTANIE_KOREKTY = "To korekta. Podaj jej przyczynę w pełnym oknie księgowania."
_PYTANIE_ZALICZKI = (
    "Faktura jest zaliczkowa. Zaliczka nie jest jeszcze kosztem. Koszt wpisz w miesiącu faktury końcowej, "
    "a przy zaliczce na 100% w miesiącu dostawy albo wykonania usługi."
)
_PYTANIE_ROZLICZENIA = "Które zaliczki rozlicza ta faktura?"
_PYTANIE_MAJATKU = "Reguła wskazuje środek trwały albo samochód. Uzupełnij dane w pełnym oknie."
_PYTANIE_ZAMKNIETEGO = "Miesiąc faktury jest zamknięty. W którym miesiącu ująć koszt?"
_PYTANIE_WYDATKU = "Co to za wydatek?"
_PYTANIE_KOLUMNY = "W której kolumnie ująć koszt?"
_ZDANIE_BRAK_KURSU = "Brak kursu NBP. Uzupełnij kurs przy fakturze."
_ZDANIE_HISTORIA_PUSTA = "Reguła nie ma jeszcze historii"
_ZDANIE_TAK_SAMO = "Tak samo jak poprzednio"
_ZDANIE_PELNE_BEZ_PRAWA = (
    "Reguła mówi o pełnym odliczeniu, a w dniu wpływu firma nie była czynnym podatnikiem VAT"
)
_ZDANIE_PROGU = "Powyżej 10 000 zł. Jeśli to sprzęt na dłużej niż rok, wybierz Samochód albo sprzęt."
_ZDANIE_RYCZALT = "Zakupy na ryczałcie ujmiesz tu po aktualizacji."


def zbierz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    decyzje: Mapping[str, DecyzjaPaczki],
    wczesniejsze: tuple[model.PozycjaPaczki, ...],
) -> tuple[model.PozycjaPaczki, ...]:
    """Pozycje zakupów miesiąca `okres` (otwartego). Czysty odczyt: reguły i historia po jednym odczycie każda.

    Czynna decyzja człowieka o tym samym odcisku idzie przed regułami. `wczesniejsze` czytają dopiero kolejne rodzaje
    (przychody, bank); zakupy ich nie potrzebują."""
    del wczesniejsze
    reguly = {r.sprzedawca_nip: r for r in kpir_reguly.reguly(conn)}
    historia = kpir_reguly.historia_sprzedawcow(conn)
    netto = _netto_w_zlotych(conn)
    pozycje: list[model.PozycjaPaczki] = []
    for faktura in _kandydaci(cfg, conn, okres):
        if _ryczalt(conn, faktura):
            continue
        pozycje.append(_pozycja(cfg, conn, okres, faktura, reguly, historia, netto.get(faktura.id), decyzje))
    return tuple(pozycje)


def komunikat(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> str:
    """Zdanie dla miesiąca, w którym jest zakup podatnika ryczałtu, którego paczka jeszcze nie ujmuje. Pusty, gdy takiego nie ma."""
    del cfg
    for faktura in ksef_widok.faktury_zakupu_roku(conn, int(okres[:4])):
        if faktura.mozna_zaksiegowac and faktura.data_wystawienia[:7] == okres and _ryczalt(conn, faktura):
            return _ZDANIE_RYCZALT
    return ""


def wykonaj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    operacja: str,
    argumenty: Mapping[str, str],
) -> model.Skutek:
    """Zapisuje pozycję przez tę samą usługę co `kpir zaksieguj zakup` i zwraca skutek. Wołana w próbie, więc
    wszystko, co zapisze, zniknie razem z nią."""
    if operacja == OPERACJA_POMIN:
        return _pomin(cfg, conn, kontekst=kontekst, argumenty=argumenty)
    if operacja != OPERACJA:
        raise NieprawidloweDaneError(f"Nieznana operacja paczki: {operacja}.", kod="paczka.nieznana_operacja")
    kolumna = argumenty.get("kolumna")
    if not kolumna:
        raise NieprawidloweDaneError("Wybierz kolumnę kosztu.", kod="paczka.brak_kolumny")
    odliczenie: PrawoDoOdliczenia | None
    odliczenie_arg = argumenty.get("odliczenie", "przepis")
    if odliczenie_arg == "przepis":
        odliczenie = None
    else:
        odliczenie = _ODLICZENIA.get(odliczenie_arg)
        if odliczenie is None:
            raise NieprawidloweDaneError(
                f"Nieznane prawo do odliczenia: {odliczenie_arg}.", kod="paczka.odliczenie_nieznane"
            )
    proporcja = Decimal(argumenty["proporcja"]) if "proporcja" in argumenty else None
    podstawa: PodstawaCzesciowego | None = None
    podstawa_arg = argumenty.get("podstawa_czesciowego")
    if podstawa_arg is not None:
        podstawa = _PODSTAWY.get(podstawa_arg)
        if podstawa is None:
            raise NieprawidloweDaneError(
                f"Nieznane źródło proporcji: {podstawa_arg}.", kod="paczka.podstawa_nieznana"
            )
    miesiac = argumenty["miesiac"]
    faktura_id = int(argumenty["faktura_id"])
    if argumenty.get("reprezentacja") == "tak":
        _oznacz_reprezentacje(cfg, conn, kontekst, faktura_id)
    zapis = uslugi_kpir.zaksieguj_zakup(
        cfg,
        conn,
        faktura_id,
        kontekst=kontekst,
        miesiac=miesiac,
        kolumna_kosztu=kolumna,
        odliczenie=odliczenie,
        proporcja=proporcja,
        podstawa_czesciowego=podstawa,
    )
    return model.Skutek(
        koszt=_koszt_kpir(conn, zapis.wpis_id),
        vat_odliczony=_vat_odliczony(conn, zapis.rejestr_vat_id),
        zaplata=None,
        zdania=(f"Kolumna {kolumna}, {miesiac}",),
    )


def _oznacz_reprezentacje(cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst, faktura_id: int) -> None:
    """Zakup z reprezentacją nie ma kosztu w KPiR. Oznaczenie idzie przed zapisem w tej samej próbie; gdy faktura
    jest już oznaczona, nie wołam go drugi raz."""
    wiersz = conn.execute("SELECT COALESCE(reprezentacja, 0) FROM faktura_zakupu WHERE id = ?", (faktura_id,)).fetchone()
    if wiersz is not None and int(wiersz[0]) == 1:
        return
    uslugi_kpir.oznacz_zakup_jako_reprezentacje(cfg, conn, kontekst=kontekst, faktura_zakupu_id=faktura_id, reprezentacja=True)


def _pomin(cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, argumenty: Mapping[str, str]) -> model.Skutek:
    """„Nie księguję”: pominięcie faktury przez tę samą usługę co `ksef pomin`. Pusty powód odmawia tam."""
    uslugi_ksef.pomin_fakture_zakupu(
        cfg, conn, int(argumenty["faktura_id"]), powod=argumenty.get("powod", ""), kontekst=kontekst
    )
    return model.Skutek(
        koszt=Decimal("0.00"),
        vat_odliczony=Decimal("0.00"),
        zaplata=None,
        zdania=("Faktura nie wejdzie do księgi",),
    )


def _warianty_wydatku(faktura: ksef_widok.WierszFakturyZakupu, miesiac: str) -> tuple[model.Wariant, ...]:
    """Drogi z pytania o kolumnę (także „Co to za wydatek?”): kolumny kosztu, reprezentacja, nie księguję, pełne
    okno. `miesiac` to miesiąc ujęcia, który zapis dostanie."""

    def zapis(kod: str, etykieta: str, kolumna: str, *dodatkowe: tuple[str, str]) -> model.Wariant:
        return model.Wariant(
            kod=kod,
            etykieta=etykieta,
            operacja=OPERACJA,
            argumenty=_argumenty(faktura.id, miesiac, kolumna, "przepis", None, None) + dodatkowe,
            skutek=None,
            otworz=None,
            odmowa=None,
        )

    return (
        zapis("kolumna_12", "Towar lub materiały", "12"),
        zapis("kolumna_13", "Transport i koszty zakupu", "13"),
        zapis("kolumna_15", "Pozostałe koszty", "15"),
        zapis("reprezentacja", "Reprezentacja", "15", ("reprezentacja", "tak")),
        model.Wariant(
            kod="nie_ksieguje",
            etykieta="Nie księguję",
            operacja=OPERACJA_POMIN,
            argumenty=(("faktura_id", str(faktura.id)),),
            skutek=None,
            otworz=None,
            odmowa=None,
        ),
        model.Wariant(
            kod="pelne_okno",
            etykieta="Samochód albo sprzęt",
            operacja="",
            argumenty=(),
            skutek=None,
            otworz="faktury_zakup",
            odmowa=None,
        ),
    )


#: Kolumna, prawo do odliczenia, proporcja i podstawa częściowego odliczenia z reguły albo historii.
_Propozycja = tuple[str, str, Decimal | None, str | None]


def _propozycja_kolumny(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura: ksef_widok.WierszFakturyZakupu,
    reguly: Mapping[str, kpir_reguly.RegulaZakupu],
    historia: Mapping[str, kpir_reguly.HistoriaSprzedawcy],
) -> _Propozycja | None:
    """Propozycja tak jak w `_z_reguly` i `_z_historii`. `None`, gdy żadnej nie ma, gdy to korekta albo zaliczka (idą
    przez okno) albo gdy prawa nie da się ustalić. Wtedy wybór miesiąca zostawia pytanie o kolumnę."""
    if faktura.rodzaj_faktury in kpir_model.RODZAJE_KOREKTY_ZAKUPU or faktura.rodzaj_faktury in ("ZAL", "ROZ"):
        return None
    nip = _nip(faktura)
    regula = reguly.get(nip) if nip is not None else None
    kolumna: str
    prawo: str
    proporcja: Decimal | None
    podstawa: str | None
    if regula is not None:
        if regula.srodek_trwaly or regula.podstawa_czesciowego == "pojazd_86a":
            return None
        kolumna = regula.kolumna_kosztu
        prawo = regula.prawo_do_odliczenia
        proporcja = regula.proporcja
        podstawa = regula.podstawa_czesciowego
    else:
        wpis = historia.get(nip) if nip is not None else None
        if wpis is None or len(wpis.decyzje) != 1:
            return None
        (decyzja,) = wpis.decyzje
        kolumna, prawo, proporcja_txt, srodek, podstawa = decyzja
        if srodek or podstawa == "pojazd_86a":
            return None
        proporcja = Decimal(proporcja_txt) if proporcja_txt is not None else None
    try:
        odliczenie, _bez_prawa = _prawo(cfg, conn, faktura.id, prawo)
    except NieprawidloweDaneError:
        return None
    if odliczenie != "czesciowe":
        return (kolumna, odliczenie, None, None)
    return (kolumna, odliczenie, proporcja, podstawa)


def _wariant_miesiaca(
    faktura: ksef_widok.WierszFakturyZakupu, miesiac: str, propozycja: _Propozycja | None
) -> model.Wariant:
    """Wariant „Ująć w miesiąc”. Z propozycją kolumny to pełny zapis. Bez niej zapamiętuje sam miesiąc (`operacja`
    pusta), a kolumnę pyta osobne pytanie po tej odpowiedzi."""
    if propozycja is None:
        return model.Wariant(
            kod=f"miesiac_{miesiac}",
            etykieta=f"Ująć w {miesiac}",
            operacja="",
            argumenty=(("faktura_id", str(faktura.id)), ("miesiac", miesiac), ("odliczenie", "przepis")),
            skutek=None,
            otworz=None,
            odmowa=None,
        )
    kolumna, odliczenie, proporcja, podstawa = propozycja
    return model.Wariant(
        kod=f"miesiac_{miesiac}",
        etykieta=f"Ująć w {miesiac}",
        operacja=OPERACJA,
        argumenty=_argumenty(faktura.id, miesiac, kolumna, odliczenie, proporcja, podstawa),
        skutek=None,
        otworz=None,
        odmowa=None,
    )


def _warianty_miesiaca(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura: ksef_widok.WierszFakturyZakupu,
    propozycja: _Propozycja | None,
) -> tuple[model.Wariant, ...]:
    """Do trzech najbliższych otwartych miesięcy roku faktury, po miesiącu faktury. Wariant niesie kolumnę tylko wtedy,
    gdy reguła albo historia ją podaje (`_propozycja_kolumny`)."""
    rok = faktura.data_wystawienia[:4]
    po_fakturze = faktura.data_wystawienia[:7]
    wynik: list[model.Wariant] = []
    for numer in range(1, 13):
        kandydat = f"{rok}-{numer:02d}"
        if kandydat <= po_fakturze or zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, kandydat):
            continue
        wynik.append(_wariant_miesiaca(faktura, kandydat, propozycja))
        if len(wynik) == 3:
            break
    return tuple(wynik)


def _kandydaci(cfg: Konfiguracja, conn: sqlite3.Connection, okres: str) -> list[ksef_widok.WierszFakturyZakupu]:
    """Faktury, które miesiąc `okres` przejmuje: wystawione w nim albo w zamkniętym miesiącu, którego pierwszy otwarty
    następny to `okres`. Tylko takie, które można zaksięgować."""
    lata = {model.przesun(okres, -o)[:4] for o in range(model.MAKS_PRZESUNIEC_MIESIECY + 1)}
    otwarcie: dict[str, str] = {}
    wynik: list[ksef_widok.WierszFakturyZakupu] = []
    for rok in sorted(lata):
        for faktura in ksef_widok.faktury_zakupu_roku(conn, int(rok)):
            if not faktura.mozna_zaksiegowac:
                continue
            miesiac = faktura.data_wystawienia[:7]
            if miesiac not in otwarcie:
                otwarcie[miesiac] = model.okres_pozycji(cfg, conn, miesiac)
            if otwarcie[miesiac] == okres:
                wynik.append(faktura)
    return sorted(wynik, key=lambda f: (f.data_wystawienia, f.id))


def _pozycja(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    faktura: ksef_widok.WierszFakturyZakupu,
    reguly: Mapping[str, kpir_reguly.RegulaZakupu],
    historia: Mapping[str, kpir_reguly.HistoriaSprzedawcy],
    netto_zl: Decimal | None,
    decyzje: Mapping[str, DecyzjaPaczki],
) -> model.PozycjaPaczki:
    odcisk = model.odcisk(
        {
            "id": faktura.id,
            "netto": faktura.netto,
            "vat": faktura.vat,
            "brutto": faktura.brutto,
            "waluta": faktura.waluta,
            "kurs_nbp": faktura.kurs_nbp,
            "sprzedawca_nip": faktura.sprzedawca_nip,
            "data_wystawienia": faktura.data_wystawienia,
            "status_walidacji_xsd": faktura.status_walidacji_xsd,
            "rodzaj_faktury": faktura.rodzaj_faktury,
        }
    )
    czynna = decyzje.get(f"zakup:{faktura.id}")
    if czynna is not None:
        if czynna.odcisk_danych != odcisk:
            return _zbuduj(
                faktura,
                odcisk,
                grupa="pytanie",
                podstawa="faktura zmieniła się po odpowiedzi",
                pytanie=f"Faktura zmieniła się po Twojej uwadze: {czynna.uwaga}",
                warianty=_warianty_wydatku(faktura, okres),
            )
        if not czynna.operacja:
            miesiac = dict(czynna.argumenty)["miesiac"]
            return _zbuduj(
                faktura,
                odcisk,
                grupa="pytanie",
                podstawa="miesiąc wybrany, kolumna do wyboru",
                pytanie=_PYTANIE_KOLUMNY,
                warianty=_warianty_wydatku(faktura, miesiac),
                uwaga=f"Koszt ujmiesz w {miesiac}.",
            )
        return _zbuduj(
            faktura,
            odcisk,
            grupa="do_sprawdzenia",
            podstawa="odpowiedź człowieka",
            operacja=czynna.operacja,
            argumenty=czynna.argumenty,
            uwaga=czynna.uwaga,
        )

    miesiac = faktura.data_wystawienia[:7]
    if miesiac != okres:
        rok = int(faktura.data_wystawienia[:4])
        if _rok_zamkniety(conn, rok):
            return _zbuduj(
                faktura,
                odcisk,
                grupa="zablokowana",
                podstawa="rok zamknięty",
                uwaga=(
                    f"Rok {rok} jest zamknięty, więc otwarcie jego miesiąca nie zadziała. "
                    "Koszt tej faktury zostaje do ujęcia tylko przez korektę."
                ),
            )
        # Korekta z KSeF nie ma wyboru miesiąca: rozstrzyga ją pełne okno, jak w otwartym miesiącu (poniżej).
        if faktura.rodzaj_faktury not in kpir_model.RODZAJE_KOREKTY_ZAKUPU:
            propozycja = _propozycja_kolumny(cfg, conn, faktura, reguly, historia)
            return _zbuduj(
                faktura,
                odcisk,
                grupa="pytanie",
                podstawa="miesiąc zamknięty",
                pytanie=_PYTANIE_ZAMKNIETEGO,
                warianty=_warianty_miesiaca(cfg, conn, faktura, propozycja),
            )

    if faktura.rodzaj_faktury in kpir_model.RODZAJE_KOREKTY_ZAKUPU:
        return _zbuduj(
            faktura, odcisk, grupa="pytanie", podstawa="korekta z KSeF", pytanie=_PYTANIE_KOREKTY, warianty=(_OKNO,)
        )
    if faktura.rodzaj_faktury == "ZAL":
        return _zbuduj(
            faktura, odcisk, grupa="pytanie", podstawa="zaliczka z KSeF", pytanie=_PYTANIE_ZALICZKI, warianty=(_OKNO,)
        )
    if faktura.rodzaj_faktury == "ROZ":
        return _zbuduj(
            faktura, odcisk, grupa="pytanie", podstawa="rozliczenie zaliczek z KSeF", pytanie=_PYTANIE_ROZLICZENIA,
            warianty=(_OKNO,),
        )

    nip = _nip(faktura)
    regula = reguly.get(nip) if nip is not None else None
    if regula is not None and (regula.srodek_trwaly or regula.podstawa_czesciowego == "pojazd_86a"):
        return _zbuduj(
            faktura,
            odcisk,
            grupa="pytanie",
            podstawa="reguła: środek trwały albo samochód",
            pytanie=_PYTANIE_MAJATKU,
            warianty=(_OKNO,),
            regula_id=regula.regula_id,
        )
    if faktura.potrzebuje_kursu:
        return _zbuduj(
            faktura, odcisk, grupa="zablokowana", podstawa="brak kursu NBP", uwaga=_ZDANIE_BRAK_KURSU
        )

    wpis_historii = historia.get(nip) if nip is not None else None
    if regula is not None:
        return _z_reguly(cfg, conn, okres, faktura, odcisk, regula, wpis_historii, netto_zl)
    if wpis_historii is not None and len(wpis_historii.decyzje) == 1:
        (decyzja,) = wpis_historii.decyzje
        _kolumna, _odliczenie, _proporcja, srodek, podstawa = decyzja
        if not srodek and podstawa != "pojazd_86a":
            return _z_historii(cfg, conn, okres, faktura, odcisk, decyzja, netto_zl)
    return _zbuduj(
        faktura,
        odcisk,
        grupa="pytanie",
        podstawa="brak reguły i historii",
        pytanie=_PYTANIE_WYDATKU,
        warianty=_warianty_wydatku(faktura, okres),
    )


def _z_reguly(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    faktura: ksef_widok.WierszFakturyZakupu,
    odcisk: str,
    regula: kpir_reguly.RegulaZakupu,
    historia: kpir_reguly.HistoriaSprzedawcy | None,
    netto_zl: Decimal | None,
) -> model.PozycjaPaczki:
    try:
        odliczenie, bez_prawa = _prawo(cfg, conn, faktura.id, regula.prawo_do_odliczenia)
    except NieprawidloweDaneError as blad:
        return _zbuduj(faktura, odcisk, grupa="zablokowana", podstawa="odmowa prawa do odliczenia", uwaga=str(blad))
    kwota = abs(netto_zl) if netto_zl is not None else None
    if kwota is None:
        return _zbuduj(faktura, odcisk, grupa="zablokowana", podstawa="brak kwoty w złotych", uwaga=_ZDANIE_BRAK_KURSU)

    uwagi: list[str] = []
    if bez_prawa:
        grupa: model.Grupa = "do_sprawdzenia"
        uwagi.append(_ZDANIE_PELNE_BEZ_PRAWA)
    elif historia is None or historia.najwyzsza_kwota is None:
        grupa = "do_sprawdzenia"
        uwagi.append(_ZDANIE_HISTORIA_PUSTA)
    elif kwota <= historia.najwyzsza_kwota:
        grupa = "z_reguly"
    else:
        grupa = "do_sprawdzenia"
        uwagi.append(_zdanie_wielokrotnosci(kwota, historia.najwyzsza_kwota))
    if regula.kolumna_kosztu == "15" and kwota > kpir_model.PROG_SRODKA_TRWALEGO:
        grupa = "do_sprawdzenia"
        uwagi.append(_ZDANIE_PROGU)

    czesciowe = odliczenie == "czesciowe"
    return _zbuduj(
        faktura,
        odcisk,
        grupa=grupa,
        podstawa="reguła sprzedawcy",
        operacja=OPERACJA,
        argumenty=_argumenty(
            faktura.id,
            okres,
            regula.kolumna_kosztu,
            odliczenie,
            regula.proporcja if czesciowe else None,
            regula.podstawa_czesciowego if czesciowe else None,
        ),
        uwaga=" ".join(uwagi),
        regula_id=regula.regula_id,
    )


def _z_historii(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    faktura: ksef_widok.WierszFakturyZakupu,
    odcisk: str,
    decyzja: kpir_reguly.Decyzja,
    netto_zl: Decimal | None,
) -> model.PozycjaPaczki:
    kolumna, odliczenie_historii, proporcja_txt, _srodek, podstawa = decyzja
    try:
        odliczenie, bez_prawa = _prawo(cfg, conn, faktura.id, odliczenie_historii)
    except NieprawidloweDaneError as blad:
        return _zbuduj(faktura, odcisk, grupa="zablokowana", podstawa="odmowa prawa do odliczenia", uwaga=str(blad))
    uwagi = [_ZDANIE_PELNE_BEZ_PRAWA if bez_prawa else _ZDANIE_TAK_SAMO]
    kwota = abs(netto_zl) if netto_zl is not None else None
    if kolumna == "15" and kwota is not None and kwota > kpir_model.PROG_SRODKA_TRWALEGO:
        uwagi.append(_ZDANIE_PROGU)
    czesciowe = odliczenie == "czesciowe"
    return _zbuduj(
        faktura,
        odcisk,
        grupa="do_sprawdzenia",
        podstawa="historia sprzedawcy",
        operacja=OPERACJA,
        argumenty=_argumenty(
            faktura.id,
            okres,
            kolumna,
            odliczenie,
            Decimal(proporcja_txt) if proporcja_txt is not None and czesciowe else None,
            podstawa if czesciowe else None,
        ),
        uwaga=" ".join(uwagi),
    )


def _prawo(
    cfg: Konfiguracja, conn: sqlite3.Connection, faktura_id: int, odliczenie: str
) -> tuple[str, bool]:
    """Prawo do odliczenia do argumentu zapisu. Pełne od firmy, która w dniu wpływu nie była czynnym podatnikiem, nie
    przechodzi: zwraca `przepis` (zapis weźmie prawo z przepisu) i `True`. Odmowa programu leci dalej."""
    if odliczenie != "pelne":
        return odliczenie, False
    if uslugi_kpir._prawo_domyslne(cfg, conn, faktura_id) == "brak":
        return "przepis", True
    return "pelne", False


def _zbuduj(
    faktura: ksef_widok.WierszFakturyZakupu,
    odcisk: str,
    *,
    grupa: model.Grupa,
    podstawa: str,
    pytanie: str | None = None,
    warianty: tuple[model.Wariant, ...] = (),
    operacja: str | None = None,
    argumenty: tuple[tuple[str, str], ...] = (),
    uwaga: str = "",
    regula_id: int | None = None,
) -> model.PozycjaPaczki:
    """Pozycja bez kodu: kod wypełnia paczka po policzeniu skutków, bo wchodzi do niego skutek."""
    nazwa = faktura.sprzedawca_nazwa or faktura.sprzedawca_nip or "bez NIP"
    return model.PozycjaPaczki(
        klucz=f"zakup:{faktura.id}",
        rodzaj=RODZAJ,
        grupa=grupa,
        tytul=f"Faktura {faktura.numer_faktury}, {nazwa}",
        podstawa=podstawa,
        operacja=operacja,
        argumenty=argumenty,
        odcisk_danych=odcisk,
        zalezy_od=(),
        skutek=None,
        pytanie=pytanie,
        warianty=warianty,
        powody=(),
        uwaga=uwaga,
        regula_id=regula_id,
        kod="",
    )


def _argumenty(
    faktura_id: int,
    miesiac: str,
    kolumna: str,
    odliczenie: str,
    proporcja: Decimal | None,
    podstawa: str | None,
) -> tuple[tuple[str, str], ...]:
    pary = [
        ("faktura_id", str(faktura_id)),
        ("miesiac", miesiac),
        ("kolumna", kolumna),
        ("odliczenie", odliczenie),
    ]
    if proporcja is not None:
        pary.append(("proporcja", format(proporcja, "f")))
    if podstawa is not None:
        pary.append(("podstawa_czesciowego", podstawa))
    return tuple(pary)


def _zdanie_wielokrotnosci(kwota: Decimal, najwyzsza: Decimal) -> str:
    if najwyzsza > 0:
        n = (kwota / najwyzsza).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        if n >= 2:
            return f"Kwota {n} razy większa niż najwyższa dotąd"
    return f"Kwota większa niż najwyższa dotąd ({formatuj_kwote(kwota)} zł)"


def _nip(faktura: ksef_widok.WierszFakturyZakupu) -> str | None:
    if not faktura.sprzedawca_nip:
        return None
    try:
        return kpir_reguly.znormalizuj_nip(faktura.sprzedawca_nip)
    except KpirError:
        return None


def _netto_w_zlotych(conn: sqlite3.Connection) -> dict[int, Decimal | None]:
    """|netto w złotych| każdej faktury zakupu z jednego odczytu; `None`, gdy przeliczenia nie ma."""
    wynik: dict[int, Decimal | None] = {}
    for wiersz in conn.execute(
        "SELECT id, CASE WHEN waluta = 'PLN' THEN netto ELSE netto_pln END FROM faktura_zakupu"
    ).fetchall():
        wynik[int(wiersz[0])] = None if wiersz[1] is None else abs(Decimal(str(wiersz[1])))
    return wynik


def _rok_zamkniety(conn: sqlite3.Connection, rok: int) -> bool:
    return kpir_zamkniecie_roku.czy_rok_zamkniety(conn, rok)


def _ryczalt(conn: sqlite3.Connection, faktura: ksef_widok.WierszFakturyZakupu) -> bool:
    return podatki_profil.forma_ryczalt_dnia(conn, date.fromisoformat(faktura.data_wystawienia[:10]))


def _koszt_kpir(conn: sqlite3.Connection, wpis_id: int | None) -> Decimal | None:
    """Suma kolumn 12 do 15 wpisu KPiR; `None`, gdy korekta zmieniła tylko VAT i wpisu nie ma."""
    if wpis_id is None:
        return None
    wiersz = conn.execute(
        "SELECT kol12_zakup_towarow, kol13_koszty_uboczne_zakupu, kol14_wynagrodzenia, kol15_pozostale_wydatki "
        "FROM kpir_wpis WHERE id = ?",
        (wpis_id,),
    ).fetchone()
    return sum((Decimal(str(x)) for x in wiersz if x is not None), Decimal("0"))


def _vat_odliczony(conn: sqlite3.Connection, rejestr_id: int | None) -> Decimal:
    """Suma niepustych kolumn VAT naliczonego wiersza rejestru; zero, gdy wiersza nie ma."""
    if rejestr_id is None:
        return Decimal("0.00")
    wiersz = conn.execute("SELECT k_41, k_43 FROM rejestr_vat_zakup WHERE id = ?", (rejestr_id,)).fetchone()
    return sum((Decimal(str(x)) for x in wiersz if x is not None), Decimal("0.00"))
