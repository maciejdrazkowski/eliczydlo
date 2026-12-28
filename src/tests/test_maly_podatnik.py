"""Status małego podatnika z limitem w euro: jedna funkcja dla PIT i VAT.

Liczby policzone ręcznie z przepisu (art. 5a pkt 20 ustawy o PIT, art. 2 pkt 25 lit. a ustawy o VAT):
- limit 2027 przy kursie 4,3770: 2 000 000 euro × 4,3770 = 8 754 000 zł (już w zaokrągleniu do 1000 zł);
- limit 2027 przy kursie 4,3776: 2 000 000 euro × 4,3776 = 8 755 200 zł, w zaokrągleniu do 1000 zł
  (połowa w górę, 8755,2 → 8755) = 8 755 000 zł;
- limit 2027 przy kursie 4,30: 2 000 000 euro × 4,30 = 8 600 000 zł;
- kurs na rok 2027 to kurs z pierwszego dnia roboczego października 2026 (1.10.2026 to czwartek).

Sieci nie ma: tabela NBP jest atrapą w `httpx.MockTransport`, a `nbp._dzis` przesunięte za datę kursu.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import httpx
import pytest

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kursy import nbp
from eliczydlo.podatki import maly_podatnik as podatki_maly
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import maly_podatnik as uslugi_maly
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

_DZIEN_KURSU_2027 = date(2026, 10, 1)


def _klient_nbp(kurs: str, dzien: date = _DZIEN_KURSU_2027) -> httpx.Client:
    """Tabela NBP ogłoszona `dzien` z kursem EUR `kurs` (zapis tekstowy, bez zaokrągleń)."""
    tresc = (
        '[{"table":"A","no":"193/A/NBP/2026","effectiveDate":"%s",'
        '"rates":[{"currency":"euro","code":"EUR","mid":%s}]}]' % (dzien.isoformat(), kurs)
    )

    def obsluga(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(f"/{dzien.isoformat()}/"):
            return httpx.Response(200, content=tresc.encode("utf-8"))
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(obsluga))


@pytest.fixture
def conn(tmp_path, monkeypatch):
    # Kurs z 1.10.2026 nie jest „z przyszłości” względem testu.
    monkeypatch.setattr(nbp, "_dzis", lambda: date(2027, 6, 1))
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _potwierdz(conn, kurs: str, rok: int = 2027) -> None:
    uslugi_maly.potwierdz_kurs(
        conn,
        kontekst=kontekst_testowy("test kursu małego podatnika"),
        rok=rok,
        client=_klient_nbp(kurs),
    )


def _sprzedaz_2026(conn, brutto: str) -> None:
    """Jedna faktura sprzedaży 23 % z 2026 r. o wartości `brutto` (netto + VAT 23 %).

    Rejestr sprzedaży ma klucz obcy do faktury, a testowi wystarczy sama kwota: klucz wyłączony
    tylko na czas zapisu."""
    netto = (Decimal(brutto) / Decimal("1.23")).quantize(Decimal("0.01"))
    vat = Decimal(brutto) - netto
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(
        "INSERT INTO rejestr_vat_sprzedaz (okres, faktura_sprzedazy_id, nr_kontrahenta, "
        "nazwa_kontrahenta, dowod_sprzedazy, data_wystawienia, k_19, k_20) "
        "VALUES ('2026-06', 1, '1234563218', 'Kontrahent', 'FV/2026/1', '2026-06-10', ?, ?)",
        (str(netto), str(vat)),
    )
    conn.execute("PRAGMA foreign_keys = ON")


def test_limit_pit_2027_z_kursu_4_3770(conn):
    _potwierdz(conn, "4.3770")
    assert (
        podatki_maly.limit_zl(conn, klucz=rejestr_regul.MALY_PODATNIK_PIT_EURO, rok=2027)
        == Decimal("8754000")
    )


def test_limit_vat_2027_przy_kursie_4_30(conn):
    _potwierdz(conn, "4.30")
    assert (
        podatki_maly.limit_zl(conn, klucz=rejestr_regul.MALY_PODATNIK_VAT_EURO, rok=2027)
        == Decimal("8600000")
    )


def test_limit_zaokragla_polowe_w_gore_do_1000_zl(conn):
    _potwierdz(conn, "4.3776")
    assert (
        podatki_maly.limit_zl(conn, klucz=rejestr_regul.MALY_PODATNIK_VAT_EURO, rok=2027)
        == Decimal("8755000")
    )


def test_granica_limitu_mieści_sie_a_zlotowka_wiecej_juz_nie(conn):
    _potwierdz(conn, "4.30")
    klucz = rejestr_regul.MALY_PODATNIK_VAT_EURO
    assert podatki_maly.czy_maly_podatnik(
        conn, klucz=klucz, rok=2027, obrot_roku_poprzedniego=Decimal("8600000")
    )
    assert not podatki_maly.czy_maly_podatnik(
        conn, klucz=klucz, rok=2027, obrot_roku_poprzedniego=Decimal("8600001")
    )


def test_bez_potwierdzonego_kursu_program_odmawia_i_nie_zgaduje(conn):
    with pytest.raises(PodatkiError) as blad:
        podatki_maly.limit_zl(conn, klucz=rejestr_regul.MALY_PODATNIK_PIT_EURO, rok=2027)
    assert blad.value.kod == "podatki.maly_podatnik_brak_kursu"
    # Kurs wpisuje się też na ekranie VAT i JPK, więc odmowa ma go wskazać obok polecenia CLI.
    assert "ekranie „VAT i JPK”" in str(blad.value)


def test_kurs_z_innego_dnia_nie_zostaje_zapisany(conn):
    with pytest.raises(NieprawidloweDaneError) as blad:
        podatki_maly.zapisz_kurs(
            conn,
            rok=2027,
            kurs=Decimal("4.3770"),
            tabela="193/A/NBP/2026",
            data_publikacji=date(2026, 10, 2),
        )
    assert blad.value.kod == "podatki.maly_podatnik_zly_dzien_kursu"
    assert podatki_maly.kurs_potwierdzony(conn, 2027) is None


def test_v7k_bez_sprzedazy_w_roku_poprzednim_przechodzi_bez_kursu(conn):
    # Działalność zaczęła się w 2027 r., więc zero za 2026 r. jest naturalne (C076#9).
    podatki_maly.wymagaj_maly_podatnik_vat(conn, rok=2027, od_dzialalnosci=date(2027, 1, 1))


def test_v7k_przy_sprzedazy_ponad_limit_jest_odmowa(conn):
    _potwierdz(conn, "4.30")
    _sprzedaz_2026(conn, "8700000.00")
    with pytest.raises(PodatkiError) as blad:
        podatki_maly.wymagaj_maly_podatnik_vat(conn, rok=2027)
    assert blad.value.kod == "jpk.v7k_nie_maly_podatnik"


def test_generuj_jpk_v7k_odmawia_przy_sprzedazy_ponad_limit(conn, tmp_path):
    """R114#1: samo generowanie JPK_V7K ma odmówić, a nie tylko funkcja sprawdzająca. Sprzedaż 2026 to
    8 700 000,00 zł brutto przy kursie 4,30; limit 2 mln euro x 4,30 = 8 600 000 zł, więc 8 700 000 zł go przekracza.
    Bez odmowy w `jpk/v7k.py` (wołanie `wymagaj_maly_podatnik_vat` przed zbieraniem danych) powstałby plik XML
    i wiersz `jpk_v7k_deklaracja`. `generuj` czyta z `cfg` tylko `data_rozpoczecia`, zanim dojdzie do odmowy."""
    from types import SimpleNamespace

    from eliczydlo.jpk import v7k as jpk_v7k

    _potwierdz(conn, "4.30")
    _sprzedaz_2026(conn, "8700000.00")
    cfg = SimpleNamespace(data_rozpoczecia=date(2020, 1, 1))
    with pytest.raises(PodatkiError) as blad:
        jpk_v7k.generuj(conn, cfg, "2027-03")  # type: ignore[arg-type]
    assert blad.value.kod == "jpk.v7k_nie_maly_podatnik"
    assert conn.execute("SELECT COUNT(*) FROM jpk_v7k_deklaracja").fetchone()[0] == 0
    assert list(tmp_path.rglob("*.xml")) == []


def test_v7k_przy_sprzedazy_rownej_limitowi_przechodzi(conn):
    _potwierdz(conn, "4.30")
    _sprzedaz_2026(conn, "8600000.00")
    podatki_maly.wymagaj_maly_podatnik_vat(conn, rok=2027)


def test_v7k_przy_sprzedazy_bez_kursu_odmawia_nie_zgadujac(conn):
    _sprzedaz_2026(conn, "100.00")
    with pytest.raises(PodatkiError) as blad:
        podatki_maly.wymagaj_maly_podatnik_vat(conn, rok=2027)
    assert blad.value.kod == "podatki.maly_podatnik_brak_kursu"


def test_cli_zapisuje_kurs_i_pokazuje_go_bez_sieci(tmp_path, monkeypatch, capsys):
    """Polecenie `maly-podatnik kurs zapisz` pobiera kurs z dnia przepisu (tu atrapa NBP) i zapisuje go;
    `kurs pokaz` czyta go z bazy. Przed zapisem pokaz kończy się kodem 1: bez kursu nie ma limitu."""
    from eliczydlo.__main__ import main
    from eliczydlo.kursy.nbp import WynikKursu
    from eliczydlo.uslugi import inicjacja
    from tests.conftest import NIP_TESTOWY

    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "firma",
        kontekst=kontekst_testowy("założenie podmiotu"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=date(2027, 1, 1),
        forma_prawna="sp_zoo",
    )
    plik = str(wynik.plik_config)
    assert main(["--config", plik, "maly-podatnik", "kurs", "pokaz", "--rok", "2027"]) == 1
    assert "nie ma potwierdzonego kursu" in capsys.readouterr().out

    def kurs_dnia(waluta, dzien, client=None):
        assert (waluta, dzien) == ("EUR", _DZIEN_KURSU_2027)
        return WynikKursu(
            waluta="EUR",
            na_dzien=dzien,
            kurs=Decimal("4.3770"),
            tabela="193/A/NBP/2026",
            data_publikacji=dzien,
        )

    monkeypatch.setattr(nbp, "kurs_dnia", kurs_dnia)
    assert main(["--config", plik, "maly-podatnik", "kurs", "zapisz", "--rok", "2027"]) == 0
    capsys.readouterr()
    assert main(["--config", plik, "maly-podatnik", "kurs", "pokaz", "--rok", "2027"]) == 0
    assert "Kurs euro na rok 2027: 4,3770 (tabela 193/A/NBP/2026" in capsys.readouterr().out


def _przychod_kontekst(opis: str):
    return kontekst_testowy(f"przychód małego podatnika: {opis}")


def _dziennik_przychodu(conn, rok: int) -> int:
    return conn.execute(
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ? AND encja_id = ?",
        (podatki_maly.OPERACJA_PRZYCHOD_MALEGO, rok),
    ).fetchone()[0]


def test_uslugi_przychod_bez_kwoty_odmawia_i_nic_nie_zapisuje(conn):
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_maly.zapisz_przychod(conn, kontekst=_przychod_kontekst("brak kwoty"), rok=2025, kwota="  ")
    assert blad.value.kod == "podatki.maly_podatnik_przychod_brak_kwoty"
    assert podatki_maly.przychod_potwierdzony(conn, 2025) is None
    assert _dziennik_przychodu(conn, 2025) == 0


def test_uslugi_przychod_z_tekstu_z_odstepami_i_przecinkiem_zapisuje_kwote_z_dziennikiem(conn):
    # „1 234 567,50” to 1 234 567,50 zł: spacje tysięcy i przecinek dziesiętny, jak w formularzu.
    zapisany = uslugi_maly.zapisz_przychod(
        conn, kontekst=_przychod_kontekst("tekst z przecinkiem"), rok=2025, kwota="1 234 567,50"
    )
    assert zapisany == Decimal("1234567.50")
    assert podatki_maly.przychod_potwierdzony(conn, 2025) == Decimal("1234567.50")
    assert _dziennik_przychodu(conn, 2025) == 1


def test_uslugi_drugie_potwierdzenie_zastepuje_wiersz_a_dziennik_ma_obie_kwoty(conn):
    uslugi_maly.zapisz_przychod(conn, kontekst=_przychod_kontekst("pierwsze"), rok=2025, kwota="1000000")
    uslugi_maly.zapisz_przychod(conn, kontekst=_przychod_kontekst("drugie"), rok=2025, kwota="1200000")

    assert conn.execute("SELECT count(*) FROM maly_podatnik_przychod").fetchone()[0] == 1
    assert podatki_maly.przychod_potwierdzony(conn, 2025) == Decimal("1200000")
    assert _dziennik_przychodu(conn, 2025) == 2


def test_cli_zapisuje_przychod_i_odmawia_nieczytelnej_kwoty(tmp_path, capsys):
    from eliczydlo.__main__ import main
    from eliczydlo.uslugi import inicjacja
    from tests.conftest import NIP_TESTOWY

    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "jdg",
        kontekst=kontekst_testowy("przychod malego: zalozenie podmiotu"),
        nip=NIP_TESTOWY,
        nazwa="Przychod malego",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="jdg",
    )
    plik = str(wynik.plik_config)

    assert main(["--config", plik, "maly-podatnik", "przychod", "zapisz", "--rok", "2025", "--kwota", "5000000,00"]) == 0
    assert "Przychód za 2025 r.: 5000000,00 zł" in capsys.readouterr().out

    assert main(["--config", plik, "maly-podatnik", "przychod", "zapisz", "--rok", "2025", "--kwota", "sto"]) == 1
    assert "BŁĄD" in capsys.readouterr().out


def test_v7k_bez_ewidencji_za_rok_poprzedni_odmawia_przy_dzialalnosci_sprzed_roku(conn):
    """C076#9: działalność od 2025 r., rejestr za 2026 r. pusty. Obrót 0,00 zł bez wierszy to brak danych,
    nie zerowa sprzedaż, więc V7K za 2027 r. ma odmówić. Bez poprawki przechodził."""
    with pytest.raises(PodatkiError) as blad:
        podatki_maly.wymagaj_maly_podatnik_vat(conn, rok=2027, od_dzialalnosci=date(2025, 3, 1))
    assert blad.value.kod == "podatki.maly_podatnik_brak_ewidencji"
    assert "ekranie „VAT i JPK”" in str(blad.value)


def test_v7k_zero_z_ewidencja_przechodzi_przy_dzialalnosci_sprzed_roku(conn):
    """Ewidencja za 2026 r. istnieje (faktura na 0,00 zł), więc zero jest pewne i V7K przechodzi."""
    _sprzedaz_2026(conn, "0.00")
    podatki_maly.wymagaj_maly_podatnik_vat(conn, rok=2027, od_dzialalnosci=date(2025, 3, 1))


def test_metoda_kasowa_bez_ewidencji_odmawia_przy_dzialalnosci_sprzed_roku(conn):
    """C076#9, ta sama reguła na metodzie kasowej: bez profilu start to `date.min`, więc działalność jest
    sprzed 2027 r., a obrót 0,00 zł bez wierszy za 2026 r. odmawia."""
    from eliczydlo.podatki import vat_kasowy

    with pytest.raises(PodatkiError) as blad:
        vat_kasowy.wymagaj_maly_podatnik_kasowa(conn, rok=2027)
    assert blad.value.kod == "podatki.maly_podatnik_brak_ewidencji"


def test_przychod_roku_bez_profilu_na_koniec_roku_odmawia_z_powodem_w_kazdym_wywolaniu(conn):
    # KPiR za 2026 (1000 zł netto w marcu), profil nie obejmuje 31.12.2026. Odczyt i zapis przychodu idą przez tę
    # samą funkcję, więc obie odmowy niosą ten sam kod z powodem, a nie surowe `podatki.brak_profilu`.
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-03",
        data_zdarzenia=date(2026, 3, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Faktura 1",
        kwota_netto=Decimal("1000"),
        nip_pracodawcow=[],
    )
    with pytest.raises(PodatkiError) as odczyt:
        podatki_maly.przychod_roku(conn, 2026)
    assert odczyt.value.kod == "podatki.maly_podatnik_brak_profilu_roku"
    assert "31.12.2026" in str(odczyt.value)
    with pytest.raises(PodatkiError) as zapis:
        podatki_maly.zapisz_przychod(conn, rok=2026, kwota=Decimal("1000"))
    assert zapis.value.kod == "podatki.maly_podatnik_brak_profilu_roku"


def test_v7k_spolka_na_ryczalcie_ma_limit_4_mln_euro(conn):
    # Spółka na ryczałcie od dochodów spółek (art. 28j CIT) rozlicza VAT kwartalnie do 4 mln euro.
    # Sprzedaż 13 mln zł brutto przy kursie 4,30 to ok. 3,02 mln euro: powyżej limitu zwykłego małego
    # podatnika (2 mln euro, czyli 8,6 mln zł), ale poniżej limitu dla spółki na ryczale (4 mln euro, 17,2 mln zł).
    from eliczydlo.uslugi import cit as uslugi_cit

    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst_testowy("kartoteka CIT ryczałt"),
        obowiazuje_od=date(2026, 1, 1),
        status_podatnika="ryczalt",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="spółka na ryczałcie od dochodów spółek (art. 28j CIT)",
    )
    _potwierdz(conn, "4.30")
    _sprzedaz_2026(conn, "13000000.00")
    assert (
        podatki_maly.klucz_limitu_vat(conn, rok=2027)
        == rejestr_regul.VAT_KWARTALNY_RYCZALT_SPOLKI_EURO
    )
    podatki_maly.wymagaj_maly_podatnik_vat(conn, rok=2027)


def test_v7k_spolka_bez_ryczaltu_odmawia_przy_sprzedazy_ponad_2_mln_euro(conn):
    from eliczydlo.uslugi import cit as uslugi_cit

    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst_testowy("kartoteka CIT bez ryczaltu"),
        obowiazuje_od=date(2026, 1, 1),
        status_podatnika="pozostaly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="spółka poza ryczałtem",
    )
    _potwierdz(conn, "4.30")
    _sprzedaz_2026(conn, "13000000.00")
    with pytest.raises(PodatkiError) as blad:
        podatki_maly.wymagaj_maly_podatnik_vat(conn, rok=2027)
    assert blad.value.kod == "jpk.v7k_nie_maly_podatnik"


def test_zerowa_sprzedaz_zastepuje_brak_ewidencji_przy_dzialalnosci_sprzed_roku(conn):
    """Działalność od 2025 r., za 2026 r. nie ma żadnego wpisu sprzedaży. Bez potwierdzenia to odmowa.
    Po potwierdzeniu zera za 2026 r. obrót wynosi 0,00 zł i V7K za 2027 r. przechodzi."""
    uslugi_maly.potwierdz_zerowa_sprzedaz(conn, kontekst=kontekst_testowy("zerowa sprzedaż 2026"), rok=2026)
    assert podatki_maly.obrot_roku_poprzedniego_pewny(conn, rok=2027, od_dzialalnosci=date(2025, 3, 1)) == Decimal("0")
    podatki_maly.wymagaj_maly_podatnik_vat(conn, rok=2027, od_dzialalnosci=date(2025, 3, 1))


def test_zerowa_potwierdzenie_odmawia_gdy_za_rok_sa_wpisy_sprzedazy(conn):
    """Faktura za 2026 r. 1230,00 zł brutto (netto 1000,00 + VAT 230,00) to wpis sprzedaży. Zero za ten rok
    nie da się potwierdzić: odmowa z kodem, bez wiersza i bez wpisu dziennika."""
    _sprzedaz_2026(conn, "1230.00")
    with pytest.raises(PodatkiError) as blad:
        uslugi_maly.potwierdz_zerowa_sprzedaz(conn, kontekst=kontekst_testowy("zerowa sprzedaż 2026"), rok=2026)
    assert blad.value.kod == "podatki.zerowa_sprzedaz_ewidencja"
    assert conn.execute("SELECT COUNT(*) FROM zerowa_sprzedaz_vat").fetchone()[0] == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?", ("zerowa_sprzedaz_vat_potwierdzona",)
    ).fetchone()[0] == 0


def test_zerowa_potwierdzenie_nie_przeslania_sprzedazy_ktora_sie_pojawi(conn):
    """Potwierdzenie zera za 2026 r. przestaje działać, gdy pojawi się wpis sprzedaży: liczy się ewidencja.
    Faktura 1230,00 zł brutto daje obrót 1230,00 zł, a nie zero z potwierdzenia."""
    uslugi_maly.potwierdz_zerowa_sprzedaz(conn, kontekst=kontekst_testowy("zerowa sprzedaż 2026"), rok=2026)
    _sprzedaz_2026(conn, "1230.00")
    assert podatki_maly.obrot_roku_poprzedniego_pewny(
        conn, rok=2027, od_dzialalnosci=date(2025, 3, 1)
    ) == Decimal("1230.00")


def test_zerowa_potwierdzenie_jest_jedno_na_rok_i_cofniecie_wraca_do_odmowy(conn):
    uslugi_maly.potwierdz_zerowa_sprzedaz(conn, kontekst=kontekst_testowy("zerowa sprzedaż 2026"), rok=2026)
    with pytest.raises(PodatkiError) as drugi:
        uslugi_maly.potwierdz_zerowa_sprzedaz(conn, kontekst=kontekst_testowy("zerowa sprzedaż 2026"), rok=2026)
    assert drugi.value.kod == "podatki.zerowa_sprzedaz_potwierdzona"

    uslugi_maly.cofnij_zerowa_sprzedaz(conn, kontekst=kontekst_testowy("cofnięcie 2026"), rok=2026)
    assert conn.execute("SELECT COUNT(*) FROM zerowa_sprzedaz_vat").fetchone()[0] == 0
    with pytest.raises(PodatkiError) as bez_potwierdzenia:
        podatki_maly.wymagaj_maly_podatnik_vat(conn, rok=2027, od_dzialalnosci=date(2025, 3, 1))
    assert bez_potwierdzenia.value.kod == "podatki.maly_podatnik_brak_ewidencji"
    with pytest.raises(PodatkiError) as drugie_cofniecie:
        uslugi_maly.cofnij_zerowa_sprzedaz(conn, kontekst=kontekst_testowy("cofnięcie 2026"), rok=2026)
    assert drugie_cofniecie.value.kod == "podatki.zerowa_sprzedaz_brak"


@pytest.mark.parametrize("rok", [1999, 3000, 20266])
def test_zerowa_sprzedaz_rok_poza_zakresem_odmawia_bez_wiersza(conn, rok):
    """Literówka w roku (20266) albo rok poza 2000-2999. Przed poprawką pierwsze wywołanie
    rzuca `sqlite3.IntegrityError` z CHECK migracji, a asercja `pytest.raises(PodatkiError)` pada na tym
    wyjątku. Po poprawce: `PodatkiError` z kodem `podatki.zerowa_sprzedaz_rok`, bez wiersza i bez wpisu w dzienniku."""
    with pytest.raises(PodatkiError) as blad:
        uslugi_maly.potwierdz_zerowa_sprzedaz(conn, kontekst=kontekst_testowy("zerowa sprzedaż"), rok=rok)
    assert blad.value.kod == "podatki.zerowa_sprzedaz_rok"
    assert conn.execute("SELECT COUNT(*) FROM zerowa_sprzedaz_vat").fetchone()[0] == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?", ("zerowa_sprzedaz_vat_potwierdzona",)
    ).fetchone()[0] == 0


def test_zerowa_potwierdzenie_ma_znacznik_podmiotu_i_slad_w_dzienniku(conn):
    uslugi_maly.potwierdz_zerowa_sprzedaz(conn, kontekst=kontekst_testowy("zerowa sprzedaż 2026"), rok=2026)
    assert conn.execute("SELECT entity_id, rok FROM zerowa_sprzedaz_vat").fetchall() == [(NIP_TESTOWY, 2026)]
    assert conn.execute(
        "SELECT operacja, encja FROM dziennik_zdarzen WHERE encja = 'zerowa_sprzedaz_vat'"
    ).fetchall() == [("zerowa_sprzedaz_vat_potwierdzona", "zerowa_sprzedaz_vat")]


def test_cli_zerowa_sprzedaz_potwierdza_odmawia_i_cofa(tmp_path, capsys):
    """`maly-podatnik zerowa-sprzedaz potwierdz|cofnij --rok R`: potwierdzenie przechodzi, drugie odmawia kodem 1,
    cofnięcie zdejmuje wiersz, a cofnięcie bez wiersza też kończy się kodem 1."""
    from eliczydlo.__main__ import main
    from eliczydlo.uslugi import inicjacja

    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "firma",
        kontekst=kontekst_testowy("założenie podmiotu"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=date(2027, 1, 1),
        forma_prawna="sp_zoo",
    )
    plik = str(wynik.plik_config)
    potwierdz = ["--config", plik, "maly-podatnik", "zerowa-sprzedaz", "potwierdz", "--rok", "2026"]
    cofnij = ["--config", plik, "maly-podatnik", "zerowa-sprzedaz", "cofnij", "--rok", "2026"]
    assert main(potwierdz) == 0
    assert "Zerowa sprzedaż VAT za 2026 r. zapisana." in capsys.readouterr().out
    assert main(potwierdz) == 1
    assert main(cofnij) == 0
    assert main(cofnij) == 1


def test_sprzedaz_z_kasy_wchodzi_do_limitu_vat(conn):
    # Raport dobowy z kasy nie ma faktury, a jest sprzedażą z podatkiem (art. 2 pkt 25 ustawy o VAT).
    conn.execute(
        "INSERT INTO rejestr_vat_raport_kasy (okres, dowod_sprzedazy, data_raportu, stawka, brutto, netto, "
        "podatek, k_19, k_20) VALUES ('2026-05', 'RO/2026/0001', '2026-05-31', '23', '1230.00', '1000.00', "
        "'230.00', '1000.00', '230.00')"
    )
    assert podatki_maly.obrot_sprzedazy_vat_roku(conn, 2026) == Decimal("1230.00")
    assert podatki_maly.obrot_sprzedazy_vat_roku(conn, 2027) == Decimal("0")


def test_faktura_do_paragonu_nie_wchodzi_do_limitu_drugi_raz(conn):
    # Raport kasy za maj 2026 to 1230,00 zł brutto. Faktura do paragonu (FP) z tego samego utargu, 2460,00 zł
    # brutto (netto 2000,00 + VAT 460,00), jest tą samą sprzedażą: limit liczy 1230,00 zł, a nie 3690,00 zł.
    conn.execute(
        "INSERT INTO rejestr_vat_raport_kasy (okres, dowod_sprzedazy, data_raportu, stawka, brutto, netto, "
        "podatek, k_19, k_20) VALUES ('2026-05', 'RO/2026/0001', '2026-05-31', '23', '1230.00', '1000.00', "
        "'230.00', '1000.00', '230.00')"
    )
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute(
        "INSERT INTO rejestr_vat_sprzedaz (okres, faktura_sprzedazy_id, nr_kontrahenta, nazwa_kontrahenta, "
        "dowod_sprzedazy, data_wystawienia, typ_dokumentu, k_19, k_20) VALUES ('2026-05', 1, '1234563218', "
        "'Kontrahent', 'FP/2026/1', '2026-05-31', 'FP', '2000.00', '460.00')"
    )
    conn.execute("PRAGMA foreign_keys = ON")
    assert podatki_maly.obrot_sprzedazy_vat_roku(conn, 2026) == Decimal("1230.00")


def test_sama_sprzedaz_z_kasy_ponad_limit_odmawia_v7k(conn):
    # Sprzedaż tylko z kasy, bez faktur: 8 600 001,00 zł brutto. Netto 8 600 001 / 1,23 = 6 991 870,73 zł,
    # VAT 1 608 130,27 zł (suma 8 600 001,00). Limit 2 000 000 euro przy kursie 4,30 to 8 600 000 zł, więc
    # JPK_V7K nie zostaje wygenerowany.
    _potwierdz(conn, "4.30")
    conn.execute(
        "INSERT INTO rejestr_vat_raport_kasy (okres, dowod_sprzedazy, data_raportu, stawka, brutto, netto, "
        "podatek, k_19, k_20) VALUES ('2026-05', 'RO/2026/0001', '2026-05-31', '23', '8600001.00', "
        "'6991870.73', '1608130.27', '6991870.73', '1608130.27')"
    )
    with pytest.raises(PodatkiError) as blad:
        podatki_maly.wymagaj_maly_podatnik_vat(conn, rok=2027)
    assert blad.value.kod == "jpk.v7k_nie_maly_podatnik"


def test_przychod_do_progu_pit_czynnego_vat_to_sprzedaz_z_vat(conn):
    # Art. 5a pkt 20 ustawy o PIT: przychód ze sprzedaży wraz z należnym VAT. Czynny podatnik:
    # netto 8 000 000 zł + VAT 1 840 000 zł = 9 840 000 zł. Sam KPiR dałby 0 zł (brak wpisów).
    from eliczydlo.podatki import deklaracja as podatki_deklaracja
    from eliczydlo.podatki import profil as podatki_profil

    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        status_vat="czynny",
        forma_opodatkowania="liniowy",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    conn.execute(
        "INSERT INTO rejestr_vat_raport_kasy (okres, dowod_sprzedazy, data_raportu, stawka, brutto, netto, "
        "podatek, k_19, k_20) VALUES ('2026-05', 'RO/2026/0001', '2026-05-31', '23', '9840000.00', "
        "'8000000.00', '1840000.00', '8000000.00', '1840000.00')"
    )
    assert podatki_deklaracja._przychod_roku_do_progu(conn, 2026) == Decimal("9840000")


@pytest.mark.parametrize("tekst", ["-0", "-0,00"])
def test_uslugi_przychod_minus_zero_zapisuje_zero_bez_znaku(conn, tekst):
    # CR3: „-0” i „-0,00” dawały wpis z minusem, którego CHECK migracji nie przyjmuje (IntegrityError).
    zapisany = uslugi_maly.zapisz_przychod(
        conn, kontekst=_przychod_kontekst(f"zero ze znakiem {tekst}"), rok=2025, kwota=tekst
    )
    assert zapisany == 0
    surowy = conn.execute("SELECT kwota FROM maly_podatnik_przychod WHERE rok = 2025").fetchone()[0]
    assert not surowy.startswith("-")
    assert _dziennik_przychodu(conn, 2025) == 1


def test_przychod_zdaniem_bez_danych_mowi_co_wpisac(conn):
    tekst = uslugi_maly.przychod_zdaniem(conn, rok=2025)
    assert tekst.startswith("Nie ma przychodu za 2025 r.")
    assert "maly-podatnik przychod zapisz --rok 2025 --kwota KWOTA" in tekst


def test_przychod_zdaniem_z_wpisu_pokazuje_zrodlo_i_obie_wartosci(conn):
    uslugi_maly.zapisz_przychod(conn, kontekst=_przychod_kontekst("odczyt z wpisu"), rok=2025, kwota="9000000")
    assert uslugi_maly.przychod_zdaniem(conn, rok=2025) == (
        "Przychód za 2025 r. do limitu małego podatnika: 9000000,00 zł, pochodzi z wpisu ręcznego "
        "(potwierdzenia kwotą). Ewidencja: brak. Wpis ręczny: 9000000,00 zł. "
        "Do limitu liczy się większa z nich."
    )


def test_przychod_zdaniem_z_ewidencji_pokazuje_ewidencje(conn):
    # Czynny w VAT w 2026 r.: sprzedaż brutto z raportu kasy 9 840 000 zł, bez wpisu ręcznego.
    from eliczydlo.podatki import profil as podatki_profil

    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        status_vat="czynny",
        forma_opodatkowania="liniowy",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    conn.execute(
        "INSERT INTO rejestr_vat_raport_kasy (okres, dowod_sprzedazy, data_raportu, stawka, brutto, netto, "
        "podatek, k_19, k_20) VALUES ('2026-05', 'RO/2026/0001', '2026-05-31', '23', '9840000.00', "
        "'8000000.00', '1840000.00', '8000000.00', '1840000.00')"
    )
    assert uslugi_maly.przychod_zdaniem(conn, rok=2026) == (
        "Przychód za 2026 r. do limitu małego podatnika: 9840000,00 zł, pochodzi z ewidencji "
        "(KPiR, zamknięcie roku albo rejestr VAT). Ewidencja: 9840000,00 zł. Wpis ręczny: brak. "
        "Do limitu liczy się większa z nich."
    )


def test_cli_pokaz_przychodu_pokazuje_zrodlo_i_zgadza_sie_z_usluga(tmp_path, capsys):
    from eliczydlo.__main__ import main
    from eliczydlo.uslugi import inicjacja
    from tests.conftest import NIP_TESTOWY

    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "jdg",
        kontekst=kontekst_testowy("przychod malego: pokaz, zalozenie podmiotu"),
        nip=NIP_TESTOWY,
        nazwa="Przychod pokaz",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="jdg",
    )
    plik = str(wynik.plik_config)

    assert main(["--config", plik, "maly-podatnik", "przychod", "pokaz", "--rok", "2025"]) == 0
    assert capsys.readouterr().out.strip().startswith("Nie ma przychodu za 2025 r.")

    assert main(["--config", plik, "maly-podatnik", "przychod", "zapisz", "--rok", "2025", "--kwota", "5000000,00"]) == 0
    capsys.readouterr()
    assert main(["--config", plik, "maly-podatnik", "przychod", "pokaz", "--rok", "2025"]) == 0
    wyjscie = capsys.readouterr().out.strip()
    assert "5000000,00 zł, pochodzi z wpisu ręcznego" in wyjscie
    assert "Wpis ręczny: 5000000,00 zł." in wyjscie


def test_faktura_do_paragonu_nie_liczy_sie_w_limicie_drugi_raz(conn):
    # Limit 2 000 000 euro przy kursie 4,20 to 8 400 000 zł. Sprzedaż z kasy 8 000 000,00 zł brutto (raport RO)
    # i faktura do paragonu 500 000,00 zł brutto (typ FP) to jedna sprzedaż, więc obrót to 8 000 000,00 zł.
    # Ręcznie: 8 000 000 / 1,23 = 6 504 065,04 zł netto, VAT 1 495 934,96 zł; 500 000 / 1,23 = 406 504,07 zł
    # netto, VAT 93 495,93 zł. Gdyby FP dolicza się drugi raz, obrót wyszedłby 8 500 000,00 zł i V7K by odmówił.
    _potwierdz(conn, "4.20")
    conn.execute(
        "INSERT INTO rejestr_vat_raport_kasy (okres, dowod_sprzedazy, data_raportu, stawka, brutto, netto, "
        "podatek, k_19, k_20) VALUES ('2026-05', 'RO/2026/0001', '2026-05-31', '23', '8000000.00', "
        "'6504065.04', '1495934.96', '6504065.04', '1495934.96')"
    )
    # Rejestr sprzedaży wskazuje prawdziwą fakturę (klucz obcy NOT NULL), a FP to jej wiersz z typem FP.
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-05-20", pozycje=(("23", "406504.07", "93495.93"),)
    )
    conn.execute(
        "INSERT INTO rejestr_vat_sprzedaz (okres, faktura_sprzedazy_id, nr_kontrahenta, nazwa_kontrahenta, "
        "dowod_sprzedazy, data_wystawienia, k_19, k_20, typ_dokumentu) "
        "VALUES ('2026-05', ?, 'BRAK', 'Osoba prywatna', 'FV/2026/1', '2026-05-20', "
        "'406504.07', '93495.93', 'FP')",
        (faktura_id,),
    )
    assert podatki_maly.obrot_sprzedazy_vat_roku(conn, 2026) == Decimal("8000000.00")
    podatki_maly.wymagaj_maly_podatnik_vat(conn, rok=2027)
