"""`faktury koryguj` dla spółki z o.o.: sukces z mockiem KSeF i wydruk dekretów (brief, pkt 3).

Korygowana jest ZAL/2027/1 na 615,00 zł brutto (wcześniej 1230,00 zł). Ręcznie, zgodnie z `test_korekty_spolka` (korekta ZAL rusza tylko fakturę, wpłata zostaje
na 130 / 201 w pełnej kwocie): jedyny dekret korekty to Wn 201 115,00 / Ma 221 115,00.
Salda po korekcie: 130 = 1230,00; 201 = -1115,00; 221 = -115,00.

Wysyłki idą przez `_KSeF` (ten sam mock co w testach usługi). CLI nie przyjmuje `http=`, więc
fabryka `httpx.Client` dostaje transport mocka; żadnego ruchu sieciowego.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.ksiegi import osoba
from eliczydlo.__main__ import main
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import ksiegi_dokumenty
from tests.conftest import NIP_TESTOWY, kontekst_testowy, wstaw_rachunek_wlasny_domyslny
from tests.test_faktury_korekta import _KSeF
from tests.test_korekty_spolka import _saldo
from tests.test_zaliczki_spolka import _KONIEC, _NIP_ODBIORCY, _START, _zal

#: Numery KSeF kolejnych wysyłek: ZAL = pierwsza, korekta = druga.
_KSEF_NUMERY = [
    "1122003017-20270320-1A2B3C400001-11",
    "1122003017-20270410-1A2B3C400002-12",
]


class _DzienKorekty(date):
    """Dzień wysyłki korekty: adapter bierze go z zegara (`date.today()`), a korekta online ma datę dzisiejszą."""

    @classmethod
    def today(cls) -> date:
        return date(2027, 4, 10)

    @classmethod
    def fromisoformat(cls, napis: str) -> date:
        return date.fromisoformat(napis)


@pytest.fixture
def spolka_pliki(tmp_path: Path) -> tuple[Path, Path]:
    """Spółka z okresem 2027 i planem kont, jak fixture `spolka`, ale zwraca ścieżki, bo CLI
    czyta podmiot z configu, a nie z obiektów testu."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    uslugi_ksiegi.otworz_okres_obrotowy(conn, kontekst=kontekst, nazwa="2027", data_od=_START, data_do=_KONIEC)
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    wstaw_rachunek_wlasny_domyslny(
        conn,
        iban="PL27114020040000300201355387",
        nazwa_banku="mBank",
        wlasciciel_nazwa="Testowa sp. z o.o.",
    )
    conn.close()
    return wynik.plik_config, wynik.sciezka_bazy


def test_cli_koryguj_zal_spolki_sukces_wypisuje_dekrety(spolka_pliki, monkeypatch, capsys):
    plik, sciezka_bazy = spolka_pliki
    cfg = core_config.wczytaj(sciezka_config=plik)
    mock = _KSeF(_KSEF_NUMERY)
    transport = httpx.MockTransport(mock)

    conn = db.polacz(sciezka_bazy)
    with httpx.Client(transport=transport) as client:
        zal = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
            cfg,
            conn,
            lambda numer: _zal(numer, "1230.00"),
            kontekst=kontekst_testowy("wystawienie ZAL"),
            rok=2027,
            nabywca_nip=_NIP_ODBIORCY,
            termin=None,
            tryb="online",
            seria="ZAL",
            konta={"srodki_pieniezne": "130"},
            http=client,
        )
    numer_zal = zal.wystawienie.numer
    assert zal.wystawienie.nr_ksef == _KSEF_NUMERY[0]
    conn.close()

    oryginalny = httpx.Client

    def fabryka(*args, **kwargs):
        kwargs["transport"] = transport
        return oryginalny(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", fabryka)
    # Korekta online ma datę wystawienia równą dzisiejszej (dzień wysyłki): zegar adaptera ustawiony na 2027-04-10.
    monkeypatch.setattr(polecenia, "date", _DzienKorekty)
    kod = main(
        [
            "--config",
            str(plik),
            "faktury",
            "koryguj",
            "--faktura",
            numer_zal,
            "--kwota-zaplaty",
            "615.00",
            "--przyczyna",
            "zmniejszenie zaliczki",
            "--typ-korekty",
            "2",
            "--data",
            "2027-04-10",
        ]
    )
    wyjscie = capsys.readouterr().out
    assert kod == 0, wyjscie

    assert f"Wystawiono fakturę korygującą FK/2027/1 do {numer_zal} — status: przyjeta" in wyjscie
    assert f"numer KSeF: {_KSEF_NUMERY[1]}" in wyjscie
    # Korekta ZAL rusza tylko fakturę: wpłata zostaje na 130 / 201 w pełnej kwocie (58e03b08f).
    assert wyjscie.count("  dekret ") == 1
    assert "    Wn 201 115.00" in wyjscie
    assert "    Ma 221 115.00" in wyjscie
    assert "    Wn 130 " not in wyjscie

    conn = db.polacz(sciezka_bazy)
    assert _saldo(conn, "130") == Decimal("1230.00")
    assert _saldo(conn, "201") == Decimal("-1115.00")
    assert _saldo(conn, "221") == Decimal("-115.00")
    # Rejestr VAT (k_19 netto, k_20 VAT, 23 %): ręcznie 1000,00 − 500,00 = −500,00 i 230,00 − 115,00 = −115,00; okres 2027-04.
    wiersze = conn.execute(
        "SELECT okres, k_19, k_20 FROM rejestr_vat_sprzedaz WHERE dowod_sprzedazy = ?", ("FK/2027/1",)
    ).fetchall()
    assert [(okres, Decimal(str(netto)), Decimal(str(vat))) for okres, netto, vat in wiersze] == [
        ("2027-04", Decimal("-500.00"), Decimal("-115.00"))
    ]
    conn.close()


def test_cli_koryguj_podwyzke_z_przyczyna_z_miesiaca_obowiazku_odmawia_bez_wysylki(spolka_pliki, monkeypatch, capsys):
    """`--data-przyczyny` dociera do adaptera: przyczyna z marca (miesiąc obowiązku ZAL, dostawa 20.03.2027),
    a korekta z 10.04.2027 podnosi zaliczkę, więc program odmawia (`BŁĄD:`, bo to FakturyError sprzed numeru) i wskazuje TypKorekty=1 przed
    rezerwacją numeru. Bez przekazania flagi komunikat byłby inny (`Podaj datę`).
    Ręcznie: ZAL 1230,00 zł, korekta do 2460,00 zł (podwyżka 1230,00 zł netto i VAT), inny miesiąc niż obowiązek."""
    plik, sciezka_bazy = spolka_pliki
    cfg = core_config.wczytaj(sciezka_config=plik)
    transport = httpx.MockTransport(_KSeF(_KSEF_NUMERY))

    conn = db.polacz(sciezka_bazy)
    with httpx.Client(transport=transport) as client:
        zal = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
            cfg,
            conn,
            lambda numer: _zal(numer, "1230.00"),
            kontekst=kontekst_testowy("wystawienie ZAL"),
            rok=2027,
            nabywca_nip=_NIP_ODBIORCY,
            termin=None,
            tryb="online",
            seria="ZAL",
            konta={"srodki_pieniezne": "130"},
            http=client,
        )
    numer_zal = zal.wystawienie.numer
    conn.close()

    oryginalny = httpx.Client

    def fabryka(*args, **kwargs):
        kwargs["transport"] = transport
        return oryginalny(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", fabryka)
    monkeypatch.setattr(polecenia, "date", _DzienKorekty)
    kod = main(
        [
            "--config",
            str(plik),
            "faktury",
            "koryguj",
            "--faktura",
            numer_zal,
            "--kwota-zaplaty",
            "2460.00",
            "--przyczyna",
            "zwiększenie zaliczki",
            "--typ-korekty",
            "2",
            "--data",
            "2027-04-10",
            "--przyczyna-od-wystawienia",
            "nie",
            "--data-przyczyny",
            "2027-03-25",
        ]
    )
    wyjscie = capsys.readouterr().out
    assert kod == 1, wyjscie
    # Odmowa z korekty przed numerem to FakturyError, a CLI podaje ją jako BŁĄD (C157#3), nie ODMOWA.
    assert "BŁĄD: " in wyjscie
    assert "TypKorekty=1" in wyjscie
    assert "Podaj datę" not in wyjscie
    assert "Wystawiono" not in wyjscie


_ARGUMENTY_KORYGUJ = [
    "faktury", "koryguj", "--faktura", "ZAL/2027/1", "--kwota-zaplaty", "615.00",
    "--przyczyna", "zmniejszenie zaliczki", "--typ-korekty", "2", "--data", "2027-04-10",
]


def test_cli_koryguj_odrzucona_korekta_mowi_o_odrzuceniu(spolka_pliki, monkeypatch, capsys):
    """C157#3: korekta odrzucona przez KSeF (`FakturaOdrzuconaError`, podklasa FakturyError) ma własny komunikat.
    Przed poprawką łapała ją wcześniejsza gałąź FakturyError i wychodziła jako „ODMOWA” z treścią o poleceniu,
    którego nie ma. Kwota nie dotyczy."""
    from eliczydlo.bledy import FakturaOdrzuconaError
    from eliczydlo.klienci import polecenia as klienci_polecenia

    plik, _sciezka_bazy = spolka_pliki

    def _odrzucona(*args, **kwargs):
        raise FakturaOdrzuconaError.z_odmowy(faktura_id=7, numer="FK/2027/1", powod="błędny NIP")

    monkeypatch.setattr(klienci_polecenia, "koryguj_fakture", _odrzucona)
    kod = main(["--config", str(plik), *_ARGUMENTY_KORYGUJ])

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "KSeF ODRZUCIŁ fakturę korygującą FK/2027/1." in wyjscie
    assert "ODMOWA" not in wyjscie


def test_cli_koryguj_blad_ksiegowania_po_wysylce_wskazuje_domkniecie(spolka_pliki, monkeypatch, capsys):
    """C157#3: `FakturyError` bez odrzucenia może paść po wysyłce (księgowanie). CLI nie zgaduje, którą
    z dwóch sytuacji ma przed sobą, więc podaje ją jako błąd i wskazuje, jak sprawdzić i domknąć korektę.
    Przed poprawką wychodziło jako „ODMOWA” bez tej wskazówki. Kwota nie dotyczy."""
    from eliczydlo.bledy import FakturyError
    from eliczydlo.klienci import polecenia as klienci_polecenia

    plik, _sciezka_bazy = spolka_pliki

    def _blad(*args, **kwargs):
        raise FakturyError("miesiąc zamknięty między sprawdzeniem a zapisem", kod="faktury.test")

    monkeypatch.setattr(klienci_polecenia, "koryguj_fakture", _blad)
    kod = main(["--config", str(plik), *_ARGUMENTY_KORYGUJ])

    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD: miesiąc zamknięty między sprawdzeniem a zapisem" in wyjscie
    assert "faktury dokoncz-ksiegowanie" in wyjscie
    assert "ODMOWA" not in wyjscie


def _zal_do_korekty(plik: Path, sciezka_bazy: Path, mock: _KSeF) -> str:
    """Wystawia ZAL 1230,00 zł przez mock KSeF i zwraca jej numer."""
    cfg = core_config.wczytaj(sciezka_config=plik)
    conn = db.polacz(sciezka_bazy)
    with httpx.Client(transport=httpx.MockTransport(mock)) as client:
        zal = ksiegi_dokumenty.wystaw_zadekretuj_i_zasil_rejestr(
            cfg,
            conn,
            lambda numer: _zal(numer, "1230.00"),
            kontekst=kontekst_testowy("wystawienie ZAL"),
            rok=2027,
            nabywca_nip=_NIP_ODBIORCY,
            termin=None,
            tryb="online",
            seria="ZAL",
            konta={"srodki_pieniezne": "130"},
            http=client,
        )
    conn.close()
    return zal.wystawienie.numer


def _cli_z_transportem(monkeypatch, transport: httpx.MockTransport) -> None:
    """CLI nie przyjmuje `http=`, więc fabryka `httpx.Client` dostaje transport mocka i zegar korekty."""
    oryginalny = httpx.Client

    def fabryka(*args, **kwargs):
        kwargs["transport"] = transport
        return oryginalny(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", fabryka)
    monkeypatch.setattr(polecenia, "date", _DzienKorekty)


def _koryguj_argumenty(plik: Path, numer_zal: str) -> list[str]:
    return [
        "--config", str(plik), "faktury", "koryguj", "--faktura", numer_zal, "--kwota-zaplaty", "615.00",
        "--przyczyna", "zmniejszenie zaliczki", "--typ-korekty", "2", "--data", "2027-04-10",
    ]


def test_cli_koryguj_przerwana_wysylka_mowi_ze_wynik_nieznany(spolka_pliki, monkeypatch, capsys):
    """Wyjątek HTTP po otwartej próbie wysyłki korekty nie wychodzi śladem stosu i nie wygląda jak odmowa:
    użytkownik dostaje zdanie, że wynik jest nieznany i że nie wolno wystawiać od nowa. Próba została otwarta
    przed wysyłką (atrapa woła `przed_wyslaniem`), więc nie jest to błąd sprzed wysyłki."""
    from eliczydlo.ksef import wyslij as ksef_wyslij

    plik, sciezka_bazy = spolka_pliki
    mock = _KSeF(_KSEF_NUMERY)
    numer_zal = _zal_do_korekty(plik, sciezka_bazy, mock)

    def wyslij_z_timeoutem(base_url, sesja, xml_bytes, client=None, conn=None, przed_wyslaniem=None):
        przed_wyslaniem("SESJA-KOREKTY")
        raise httpx.ReadTimeout("przekroczono czas odpowiedzi", request=httpx.Request("POST", "https://ksef.test"))

    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", wyslij_z_timeoutem)
    _cli_z_transportem(monkeypatch, httpx.MockTransport(mock))
    kod = main(_koryguj_argumenty(plik, numer_zal))

    wyjscie = capsys.readouterr().out
    assert kod == 1, wyjscie
    assert "BŁĄD: " in wyjscie
    assert "wynik jest nieznany" in wyjscie
    assert "nie wystawiaj jej od nowa" in wyjscie
    assert "ODMOWA" not in wyjscie
    assert "Wystawiono" not in wyjscie


def test_cli_koryguj_sesja_w_toku_do_konca_limitu_mowi_ze_wynik_nieznany(spolka_pliki, monkeypatch, capsys):
    """Status sesji, który nigdy nie dochodzi do 200, kończy się limitem pollingu już PO wysłaniu faktury.
    Wcześniej CLI drukowało to jako „ODMOWA”, a faktura mogła wejść do KSeF. Odstęp między pytaniami zerowy."""
    from eliczydlo.ksef import wyslij as ksef_wyslij

    plik, sciezka_bazy = spolka_pliki
    mock = _KSeF(_KSEF_NUMERY)
    numer_zal = _zal_do_korekty(plik, sciezka_bazy, mock)

    def w_toku(request: httpx.Request) -> httpx.Response:
        # Pytanie o status sesji dostaje „w toku” (kod 150), więc pętla pollingu nie przerywa się.
        if request.method == "GET" and "/sessions/" in request.url.path:
            return httpx.Response(200, json={"status": {"code": 150, "description": "w toku"}})
        return mock(request)

    monkeypatch.setattr(ksef_wyslij, "_POLL_ODSTEP_S", 0)
    _cli_z_transportem(monkeypatch, httpx.MockTransport(w_toku))
    kod = main(_koryguj_argumenty(plik, numer_zal))

    wyjscie = capsys.readouterr().out
    assert kod == 1, wyjscie
    assert "BŁĄD: Przekroczono limit czasu pollingu statusu sesji" in wyjscie
    assert "nie wystawiaj jej od nowa" in wyjscie
    assert "ODMOWA" not in wyjscie


def _wstaw_zal_do_druku(sciezka_bazy: Path) -> int:
    """Wystawiona ZAL w bazie, bo druk czyta z niej termin dosyłki po `faktura_id` (brak wiersza to odmowa)."""
    conn = db.polacz(sciezka_bazy)
    try:
        cur = conn.execute(
            """
            INSERT INTO faktura_sprzedazy (
                numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
                sprzedawca_nip, nabywca_nip, nabywca_nazwa, tryb_vat,
                netto, vat, brutto, status, tryb_wystawienia, sciezka_xml
            ) VALUES ('ZAL/2027/9', 2027, 9, '2027-03-10', '2027-03-10', ?, ?, 'Gmina Testowa', 'vat',
                      '1000.00', '230.00', '1230.00', 'przyjeta', 'online',
                      '20_BIEZACE/2027/sprzedaz/ZAL_2027_9.xml')
            """,
            (NIP_TESTOWY, _NIP_ODBIORCY),
        )
        conn.commit()
        return int(cur.lastrowid or 0)
    finally:
        conn.close()


def test_druk_wystawienia_zal_pokazuje_ostrzezenia_jak_faktura(spolka_pliki, capsys):
    """C157#4: `faktury zaliczka` i `faktury rozliczenie` drukują te same ostrzeżenia z wystawienia co
    `faktury wystaw`: biała lista, sekrety, VAT UE, termin wystawienia i limit zwolnienia. Przed poprawką
    ZAL i ROZ wypisywały tylko numer i status. Kwota nie dotyczy."""
    from types import SimpleNamespace

    from eliczydlo.__main__ import _wypisz_naglowek_wystawienia

    _plik, sciezka_bazy = spolka_pliki
    faktura_id = _wstaw_zal_do_druku(sciezka_bazy)
    wystawienie = SimpleNamespace(
        numer="ZAL/2027/9",
        status="przyjeta",
        nr_ksef=None,
        faktura_id=faktura_id,
        sciezka_upo=None,
        ostrzezenia_bialej_listy=("rachunek spoza białej listy",),
        ostrzezenia_bezpieczenstwa=("sekret w treści",),
        ostrzezenia_vat_ue=("kontrahent z UE",),
        ostrzezenia_terminu=("wystawiona po terminie",),
        ostrzezenie_pliku_upo=None,
    )
    conn = db.polacz(sciezka_bazy)
    try:
        _wypisz_naglowek_wystawienia(wystawienie, conn, ("limit zwolnienia przekroczony",))
    finally:
        conn.close()

    wyjscie = capsys.readouterr().out
    assert "  OSTRZEŻENIE: rachunek spoza białej listy" in wyjscie
    assert "  OSTRZEŻENIE (sekrety): sekret w treści" in wyjscie
    assert "  UWAGA VAT UE: kontrahent z UE" in wyjscie
    assert "  OSTRZEŻENIE (termin wystawienia): wystawiona po terminie" in wyjscie
    assert "  OSTRZEŻENIE (limit zwolnienia z VAT): limit zwolnienia przekroczony" in wyjscie
