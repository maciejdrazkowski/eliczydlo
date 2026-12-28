"""CIT: podwyższona stawka z art. 38ae dla sektora paliwowo-energetycznego (DU/2026/1584 art. 24).

Wartości oczekiwane są policzone ręcznie z przepisu, nie z kodu:

* próg z ust. 4 pkt 3: 50 000 000 euro × kurs 4,2 = 210 000 000 zł z ostatniego dnia roboczego
  roku poprzedniego (31.12.2026, czwartek);
* ust. 6, rok poprzedni 9-miesięczny: 9/12 × 50 000 000 euro × 4,2 = 157 500 000 zł;
* przychód roku poprzedniego 1 000 000 zł jest poniżej każdego progu, więc art. 38ae nie działa.

Sieci nie ma: kurs NBP pochodzi z atrapy tabeli (`_zapisz_kurs`), a `nbp._dzis` jest przesunięte,
bo okresy testowe leżą w latach 2026 i 2027, a zegar CI jest wcześniej.
"""

from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest import mock

import httpx
import pytest

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.kursy import nbp
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import osoba
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi.ksiegi import PozycjaBilansuOtwarcia, PozycjaDekretu
from tests.conftest import NIP_TESTOWY, kontekst_testowy, potwierdz_stawke_cit_testowo

_PIERWSZY_ROK_ART38AE = date(2027, 1, 1)


def _zaloz_spolke(tmp_path: Path, data_rozpoczecia: date):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=data_rozpoczecia,
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    return cfg, db.polacz(wynik.sciezka_bazy)


def _otworz_okresy(conn) -> dict[int, int]:
    """Okres 2026 (ten, z którego liczy się przychód roku poprzedniego) i okres 2027 (liczony)."""
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 1, 1))
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=date(2026, 1, 1))
    okres_2026 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst,
        nazwa="2026",
        data_od=date(2026, 1, 1),
        data_do=date(2026, 12, 31),
    )
    okres_2027 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst,
        nazwa="2027",
        data_od=date(2027, 1, 1),
        data_do=date(2027, 12, 31),
    )
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=date(2026, 1, 1),
        uchwala_data=date(2025, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2026 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst,
        okres_id=okres_2026,
        pozycje=[
            PozycjaBilansuOtwarcia(konto_numer="130", strona="Wn", kwota=Decimal("20000.00")),
            PozycjaBilansuOtwarcia(konto_numer="800", strona="Ma", kwota=Decimal("20000.00")),
        ],
    )
    return {2026: okres_2026, 2027: okres_2027}


def _dopisz_przychod(conn, data: date, kwota: Decimal) -> None:
    """Sprzedaż: 700 (Ma) i należność 200 (Wn). Przychód zespołu 7 rośnie o `kwota`."""
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy("sprzedaż"),
        data_operacji=data,
        data_zaksiegowania=data,
        opis="Sprzedaż testowa",
        pozycje=[
            PozycjaDekretu(konto_numer="200", strona="Wn", kwota=kwota),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=kwota),
        ],
    )


def _zapisz_kurs(conn, okres_id: int, kurs: str = "4.2000") -> None:
    """Kurs z atrapy tabeli NBP: ten sam kurs dla każdego dnia, o który pyta program."""

    def odpowiedz(request: httpx.Request) -> httpx.Response:
        dzien = request.url.path.rstrip("/").rsplit("/", 1)[-1]
        tresc = (
            '[{"table":"A","no":"250/A/NBP/2026","effectiveDate":"%s",'
            '"rates":[{"currency":"euro","code":"EUR","mid":%s}]}]' % (dzien, kurs)
        )
        return httpx.Response(200, text=tresc)

    with mock.patch.object(nbp, "_dzis", lambda: date.max):
        uslugi_cit.zapisz_kurs_roku_art38ae(
            conn,
            kontekst=kontekst_testowy("kurs NBP do progu art. 38ae"),
            okres_id=okres_id,
            client=httpx.Client(transport=httpx.MockTransport(odpowiedz)),
        )


@pytest.fixture
def spolka_2027(tmp_path: Path):
    """Spółka z 2026 (księgi przychodu) i 2027 (liczony). Kartoteka CIT: pozostały podatnik,
    więc stawką podstawową jest 19%, a nie 9%, i nie trzeba potwierdzać stawki 9%."""
    cfg, conn = _zaloz_spolke(tmp_path, date(2026, 1, 1))
    okresy = _otworz_okresy(conn)
    profil_2026 = uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst_testowy("kartoteka CIT"),
        obowiazuje_od=date(2026, 1, 1),
        status_podatnika="pozostaly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="test: spółka pozostała",
    )
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst_testowy("kartoteka CIT"),
        obowiazuje_od=date(2027, 1, 1),
        status_podatnika="pozostaly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="test: spółka pozostała",
    )
    return cfg, conn, okresy, profil_2026


def _przychod_2026(conn, kwota: Decimal) -> None:
    _dopisz_przychod(conn, date(2026, 6, 15), kwota)


def test_art38ae_nie_dotyczy_roku_2026_niezaleznie_od_przychodu(spolka_2027):
    cfg, conn, okresy, _ = spolka_2027
    _przychod_2026(conn, Decimal("250000000"))  # ponad próg 210 mln zł (50 mln euro × 4,2), ale rok 2026 jest poza przepisem
    zaliczka = uslugi_cit.zaliczka(cfg, conn, okres_id=okresy[2026], miesiac="2026-03")
    assert zaliczka.stawka == Decimal("0.19")


def test_przychod_roku_poprzedniego_ponizej_progu_liczy_cit_bez_zmian_i_bez_pytania(spolka_2027):
    cfg, conn, okresy, _ = spolka_2027
    _przychod_2026(conn, Decimal("1000000"))
    _zapisz_kurs(conn, okresy[2026])
    zaliczka = uslugi_cit.zaliczka(cfg, conn, okres_id=okresy[2027], miesiac="2027-03")
    assert zaliczka.stawka == Decimal("0.19")
    assert uslugi_cit.profil(conn, na_dzien=date(2027, 3, 31)).dzialalnosc_38ae is None


def test_przychod_ponad_prog_bez_odpowiedzi_odmawia_z_poleceniem(spolka_2027):
    cfg, conn, okresy, _ = spolka_2027
    # 250 mln zł > 50 mln euro × 4,2 = 210 mln zł
    _przychod_2026(conn, Decimal("250000000"))
    _zapisz_kurs(conn, okresy[2026])
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.zaliczka(cfg, conn, okres_id=okresy[2027], miesiac="2027-03")
    assert blad.value.kod == "podatki.cit_brak_odpowiedzi_art38ae"
    assert "cit art38ae odpowiedz" in str(blad.value)


def test_odpowiedz_nie_liczy_19_procent(spolka_2027):
    cfg, conn, okresy, _ = spolka_2027
    _przychod_2026(conn, Decimal("250000000"))
    _zapisz_kurs(conn, okresy[2026])
    karta = uslugi_cit.profil(conn, na_dzien=date(2027, 3, 31))
    uslugi_cit.ustaw_dzialalnosc_art38ae(
        conn, kontekst=kontekst_testowy("odpowiedź"), profil_id=karta.id, odpowiedz="nie"
    )
    assert uslugi_cit.zaliczka(cfg, conn, okres_id=okresy[2027], miesiac="2027-03").stawka == Decimal(
        "0.19"
    )


def test_odpowiedz_nie_nie_pobiera_kursu_nbp_przy_przychodzie_ponizej_progu(spolka_2027):
    """Spółka pozostała, przychód 2026 wynosi 1 000 000 zł, czyli poniżej progu 210 mln zł (50 mln euro × 4,2), i nie
    ma zapisanego kursu. Odpowiedź „nie” na pytanie z art. 38ae daje wynik bez progu, więc zaliczka za marzec 2027
    liczy się stawką 19 % bez pobierania kursu. Przed poprawką kurs był pobierany przed odczytem odpowiedzi, a
    zaliczka odmawiała o braku kursu NBP."""
    cfg, conn, okresy, _ = spolka_2027
    _przychod_2026(conn, Decimal("1000000"))
    karta = uslugi_cit.profil(conn, na_dzien=date(2027, 3, 31))
    uslugi_cit.ustaw_dzialalnosc_art38ae(
        conn, kontekst=kontekst_testowy("odpowiedź"), profil_id=karta.id, odpowiedz="nie"
    )
    zaliczka = uslugi_cit.zaliczka(cfg, conn, okres_id=okresy[2027], miesiac="2027-03")
    assert zaliczka.stawka == Decimal("0.19")


def test_odpowiedz_tak_odmawia_z_przepisem_i_nie_liczy_stawki(spolka_2027):
    cfg, conn, okresy, _ = spolka_2027
    _przychod_2026(conn, Decimal("250000000"))
    _zapisz_kurs(conn, okresy[2026])
    karta = uslugi_cit.profil(conn, na_dzien=date(2027, 3, 31))
    uslugi_cit.ustaw_dzialalnosc_art38ae(
        conn, kontekst=kontekst_testowy("odpowiedź"), profil_id=karta.id, odpowiedz="tak"
    )
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.zaliczka(cfg, conn, okres_id=okresy[2027], miesiac="2027-03")
    assert blad.value.kod == "podatki.cit_art38ae_poza_programem"
    assert "art. 38ae" in str(blad.value)
    assert "poza programem" in str(blad.value)


def test_brak_kursu_przy_przychodzie_roku_poprzedniego_odmawia_z_poleceniem(spolka_2027):
    cfg, conn, okresy, _ = spolka_2027
    _przychod_2026(conn, Decimal("1000000"))
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.zaliczka(cfg, conn, okres_id=okresy[2027], miesiac="2027-03")
    assert blad.value.kod == "podatki.cit_brak_kursu_art38ae"
    assert f"cit art38ae kurs --okres {okresy[2026]}" in str(blad.value)


def test_kurs_z_innego_dnia_niz_ostatni_dzien_roboczy_odmawia(spolka_2027):
    cfg, conn, okresy, _ = spolka_2027
    _przychod_2026(conn, Decimal("1000000"))
    okres_2026 = ksiegi_model.okres_po_id(conn, okresy[2026])
    podatki_cit.zapisz_kurs_roku_art38ae(
        conn,
        okres=okres_2026,
        dzien_kursu=date(2026, 12, 30),
        kurs=Decimal("4.2"),
        tabela="250/A/NBP/2026",
        data_publikacji=date(2026, 12, 30),
    )
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.zaliczka(cfg, conn, okres_id=okresy[2027], miesiac="2027-03")
    assert blad.value.kod == "podatki.cit_kurs_nie_z_dnia_art38ae"


def test_ostatni_dzien_roboczy_pomija_weekend_i_swieta():
    # 1.01.2027 to piątek wolny, 31.12.2026 to czwartek roboczy
    assert podatki_cit.ostatni_dzien_roboczy(date(2027, 1, 1)) == date(2026, 12, 31)
    # 2.01.2028 to niedziela, 1.01.2028 wolny (sobota): wstecz do piątku 31.12.2027
    assert podatki_cit.ostatni_dzien_roboczy(date(2028, 1, 2)) == date(2027, 12, 31)


def test_prog_roku_9_miesiecy_ma_9_dwunastych_kwoty(spolka_2027):
    cfg, conn, okresy, _ = spolka_2027
    okres_2026 = ksiegi_model.okres_po_id(conn, okresy[2026])
    okres_9 = dataclasses.replace(okres_2026, data_od=date(2026, 4, 1), data_do=date(2026, 12, 31))
    # 9/12 × 50 000 000 euro × 4,2 = 157 500 000 zł
    assert podatki_cit._prog_zl(
        rejestr_regul.CIT_ART38AE_PROG_PRZYCHODOW_EURO,
        okres_9,
        Decimal("4.2"),
        rok_stosowania=_PIERWSZY_ROK_ART38AE,
    ) == Decimal("157500000")
    # rok 12-miesięczny: 50 000 000 euro × 4,2 = 210 000 000 zł
    assert podatki_cit._prog_zl(
        rejestr_regul.CIT_ART38AE_PROG_PRZYCHODOW_EURO,
        okres_2026,
        Decimal("4.2"),
        rok_stosowania=_PIERWSZY_ROK_ART38AE,
    ) == Decimal("210000000")


def _spolka_z_rokiem_9_miesiecy(tmp_path: Path, przychod: Decimal):
    """Rok 2026 od 1.04 do 31.12 (9 miesięcy) z przychodem `przychod`, rok 2027 liczony, kartoteka
    pozostała. Zwraca konfigurację, połączenie i id okresów."""
    cfg, conn = _zaloz_spolke(tmp_path, date(2026, 4, 1))
    okresy = {}
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 4, 1))
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=date(2026, 4, 1))
    okresy[2026] = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2026", data_od=date(2026, 4, 1), data_do=date(2026, 12, 31)
    )
    okresy[2027] = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31)
    )
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=date(2026, 4, 1),
        uchwala_data=date(2026, 3, 15),
        uchwala_oznaczenie="Uchwała nr 1/2026 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst,
        obowiazuje_od=date(2027, 1, 1),
        status_podatnika="pozostaly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="test: spółka pozostała",
    )
    _dopisz_przychod(conn, date(2026, 6, 15), przychod)
    _zapisz_kurs(conn, okresy[2026])
    return cfg, conn, okresy


def test_przychod_9_miesiecy_ponad_skalowany_prog_wymaga_odpowiedzi(tmp_path: Path):
    """Rok poprzedni 9-miesięczny: próg 157 500 000 zł. Przychód 160 mln zł go przekracza, choć
    przy pełnym roku (210 mln zł) nie przekroczyłby. Zaliczka przez `uslugi.cit` pokazuje to samo."""
    cfg, conn, okresy = _spolka_z_rokiem_9_miesiecy(tmp_path, Decimal("160000000"))
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.zaliczka(cfg, conn, okres_id=okresy[2027], miesiac="2027-03")
    assert blad.value.kod == "podatki.cit_brak_odpowiedzi_art38ae"


def test_przychod_9_miesiecy_ponizej_skalowanego_progu_liczy_19_procent_bez_pytania(tmp_path: Path):
    """Ten sam rok 9-miesięczny z przychodem 150 mln zł: poniżej 157 500 000 zł (próg 9/12), więc
    zaliczka liczy się 19 % bez pytania o działalność. Skalowanie progu działa w obie strony."""
    cfg, conn, okresy = _spolka_z_rokiem_9_miesiecy(tmp_path, Decimal("150000000"))
    zaliczka = uslugi_cit.zaliczka(cfg, conn, okres_id=okresy[2027], miesiac="2027-03")
    assert zaliczka.stawka == Decimal("0.19")
    assert uslugi_cit.profil(conn, na_dzien=date(2027, 3, 31)).dzialalnosc_38ae is None


def test_odpowiedz_jest_trwale_zapisana_w_kartotece_i_w_dzienniku(spolka_2027):
    cfg, conn, _okresy, _ = spolka_2027
    karta = uslugi_cit.profil(conn, na_dzien=date(2027, 3, 31))
    uslugi_cit.ustaw_dzialalnosc_art38ae(
        conn, kontekst=kontekst_testowy("odpowiedź"), profil_id=karta.id, odpowiedz="nie"
    )
    assert uslugi_cit.profil(conn, na_dzien=date(2027, 3, 31)).dzialalnosc_38ae == "nie"
    operacje = [
        w["operacja"]
        for w in conn.execute("SELECT operacja FROM dziennik_zdarzen WHERE encja = 'profil_cit'")
    ]
    assert "odpowiedz_art38ae" in operacje


def test_odpowiedz_spoza_zbioru_i_nieistniejaca_kartoteka_odmawiaja(spolka_2027):
    cfg, conn, _okresy, _ = spolka_2027
    karta = uslugi_cit.profil(conn, na_dzien=date(2027, 3, 31))
    with pytest.raises(NieprawidloweDaneError):
        uslugi_cit.ustaw_dzialalnosc_art38ae(
            conn, kontekst=kontekst_testowy("odpowiedź"), profil_id=karta.id, odpowiedz="może"
        )
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.ustaw_dzialalnosc_art38ae(
            conn, kontekst=kontekst_testowy("odpowiedź"), profil_id=999999, odpowiedz="nie"
        )
    assert blad.value.kod == "podatki.profil_cit_nieznany"


def test_regula_progu_obowiazuje_od_2027_i_nie_wczesniej():
    klucz = rejestr_regul.CIT_ART38AE_PROG_PRZYCHODOW_EURO
    assert not rejestr_regul.obowiazuje_klucz(klucz, date(2026, 12, 31))
    assert rejestr_regul.obowiazuje_klucz(klucz, date(2027, 1, 1))
    assert rejestr_regul.wartosc(klucz, date(2027, 1, 1)) == Decimal("50000000")
    assert rejestr_regul.wartosc(
        rejestr_regul.CIT_ART38AE_PROG_GRUPY_EURO, date(2027, 1, 1)
    ) == Decimal("750000000")


def test_luka_w_ksiegach_roku_poprzedniego_odmawia_zamiast_zakladac_zera(tmp_path: Path):
    """Okres 2026 kończy się 30.06, więc rok poprzedni nie ma okresu obejmującego 31.12.2026.
    Księgi zaczęły się przed końcem roku poprzedniego, więc przychodu nie da się ustalić:
    program odmawia, zamiast przyjąć zero."""
    cfg, conn = _zaloz_spolke(tmp_path, date(2026, 1, 1))
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 1, 1))
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=date(2026, 1, 1))
    # Luka 01.07-31.12.2026 jest celowa: usługa `otworz_okres_obrotowy` jej nie przepuści (art. 3 ust. 1 pkt 9 UoR),
    # więc okresy zakłada model.
    okres_2026 = ksiegi_model.otworz_okres(conn, nazwa="2026 I poł.", data_od=date(2026, 1, 1), data_do=date(2026, 6, 30))
    okres_2027 = ksiegi_model.otworz_okres(conn, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31))
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=date(2026, 1, 1),
        uchwala_data=date(2025, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2026 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst,
        obowiazuje_od=date(2027, 1, 1),
        status_podatnika="pozostaly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="test: spółka pozostała",
    )
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.zaliczka(cfg, conn, okres_id=okres_2027, miesiac="2027-03")
    assert blad.value.kod == "podatki.cit_brak_danych_roku_poprzedniego"
    assert "2026-12-31" in str(blad.value)


def _pierwszy_okres(conn, kontekst, od: date, do_: date, nazwa: str) -> int:
    """Pierwszy okres obrotowy spółki: plan kont, osoba i polityka od pierwszego dnia okresu. Polityka
    wymaga okresu na swoim dniu obowiązywania, więc okres otwiera się pierwszy."""
    osoba.ustal(conn, nazwa="Anna Testowa", od=od)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=od)
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa=nazwa, data_od=od, data_do=do_
    )
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=od,
        uchwala_data=date(od.year - 1, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2026 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    return okres_id


def _kartoteka_pozostala(conn, kontekst, od: date, status: str = "pozostaly") -> int:
    return uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst_testowy("kartoteka CIT"),
        obowiazuje_od=od,
        status_podatnika=status,
        czestotliwosc_zaliczek="miesieczna",
        podstawa="test: sprawdzony status spółki",
    )


def test_spolka_od_2027_03_01_bez_ksiag_2026_liczy_cit_bez_pytania(tmp_path: Path):
    """Spółka założona 1.03.2027 nie miała roku 2026, więc jej przychód roku poprzedniego to zero
    i program nie pyta o działalność z art. 38ae. Zaliczka za kwiecień idzie zwykłą stawką 19 %."""
    cfg, conn = _zaloz_spolke(tmp_path, date(2027, 3, 1))
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    okres_id = _pierwszy_okres(conn, kontekst, date(2027, 3, 1), date(2027, 12, 31), "2027")
    _kartoteka_pozostala(conn, kontekst, date(2027, 3, 1))
    zaliczka = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-04")
    assert zaliczka.stawka == Decimal("0.19")
    assert uslugi_cit.profil(conn, na_dzien=date(2027, 4, 30)).dzialalnosc_38ae is None


def _spolka_od_2020_bez_ksiag_2026(tmp_path: Path, status: str = "pozostaly"):
    """Spółka istniejąca od 2020 r., program ma tylko księgi 2027 (nie ma roku 2026)."""
    cfg, conn = _zaloz_spolke(tmp_path, date(2020, 1, 1))
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    okres_id = _pierwszy_okres(conn, kontekst, date(2027, 1, 1), date(2027, 12, 31), "2027")
    karta_id = _kartoteka_pozostala(conn, kontekst, date(2027, 1, 1), status)
    return cfg, conn, kontekst, okres_id, karta_id


def test_spolka_od_2020_bez_ksiag_2026_bez_odpowiedzi_odmawia(tmp_path: Path):
    cfg, conn, _kontekst, okres_id, _karta_id = _spolka_od_2020_bez_ksiag_2026(tmp_path)
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-03")
    assert blad.value.kod == "podatki.cit_brak_odpowiedzi_art38ae"
    assert "cit art38ae odpowiedz --profil" in str(blad.value)


def test_spolka_od_2020_bez_ksiag_odpowiedz_nie_liczy_stawke_jak_dzis_a_nie_19_procent(tmp_path: Path):
    """Odpowiedź „nie” wyłącza próg: spółka małego podatnika liczy 9 % jak bez art. 38ae, a nie 19 %."""
    cfg, conn, kontekst, okres_id, karta_id = _spolka_od_2020_bez_ksiag_2026(tmp_path, "maly")
    uslugi_cit.ustaw_dzialalnosc_art38ae(
        conn, kontekst=kontekst_testowy("odpowiedź"), profil_id=karta_id, odpowiedz="nie"
    )
    potwierdz_stawke_cit_testowo(conn, okres_id)
    assert uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-03").stawka == Decimal(
        "0.09"
    )


def test_spolka_od_2020_bez_ksiag_odpowiedz_tak_odmawia_zamiast_liczyc_19_procent(tmp_path: Path):
    cfg, conn, kontekst, okres_id, karta_id = _spolka_od_2020_bez_ksiag_2026(tmp_path)
    uslugi_cit.ustaw_dzialalnosc_art38ae(
        conn, kontekst=kontekst_testowy("odpowiedź"), profil_id=karta_id, odpowiedz="tak"
    )
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.zaliczka(cfg, conn, okres_id=okres_id, miesiac="2027-03")
    assert blad.value.kod == "podatki.cit_brak_danych_roku_poprzedniego"


def test_brak_daty_rozpoczecia_bez_ksiag_odmawia_zamiast_zgadywac(tmp_path: Path):
    cfg, conn = _zaloz_spolke(tmp_path, date(2027, 3, 1))
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    okres_id = _pierwszy_okres(conn, kontekst, date(2027, 3, 1), date(2027, 12, 31), "2027")
    _kartoteka_pozostala(conn, kontekst, date(2027, 3, 1))
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    with pytest.raises(PodatkiError) as blad:
        podatki_cit.zaliczka(
            conn, okres=okres, miesiac="2027-04", poczatek_dzialalnosci=None
        )
    assert blad.value.kod == "podatki.cit_brak_danych_roku_poprzedniego"
    assert "data_rozpoczecia" in str(blad.value)


def _spolka_z_krotkim_rokiem(tmp_path: Path, odpowiedz: str):
    """Rok 2026 z przychodem 250 mln zł (ponad próg 50 mln euro × 4,2 = 210 mln zł), rok krrótki
    1.01–31.10.2027 (10 miesięcy) i rok następny 1.11.2027–31.10.2028, liczony. Kartoteka od 2027
    z odpowiedzią `odpowiedz`."""
    cfg, conn = _zaloz_spolke(tmp_path, date(2026, 1, 1))
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    okresy = {
        2026: _pierwszy_okres(conn, kontekst, date(2026, 1, 1), date(2026, 12, 31), "2026"),
        "krotki": uslugi_ksiegi.otworz_okres_obrotowy(
            conn, kontekst=kontekst, nazwa="2027 krotki", data_od=date(2027, 1, 1), data_do=date(2027, 10, 31)
        ),
        "nastepny": uslugi_ksiegi.otworz_okres_obrotowy(
            conn, kontekst=kontekst, nazwa="2028", data_od=date(2027, 11, 1), data_do=date(2028, 10, 31)
        ),
    }
    _dopisz_przychod(conn, date(2026, 6, 15), Decimal("250000000"))
    _zapisz_kurs(conn, okresy[2026])
    karta_id = _kartoteka_pozostala(conn, kontekst, date(2027, 1, 1))
    uslugi_cit.ustaw_dzialalnosc_art38ae(
        conn, kontekst=kontekst_testowy("odpowiedź"), profil_id=karta_id, odpowiedz=odpowiedz
    )
    return cfg, conn, okresy


def test_ust_3_rok_krotki_podlegajacy_przenosi_podwyzszona_stawke_na_nastepny_rok(tmp_path: Path):
    """Rok krotki (10 miesięcy) podlegał art. 38ae (przychód 2026 ponad próg, odpowiedź „tak”), więc
    ust. 3 każe stosować podwyższoną stawkę także w roku następnym, mimo że przychód w nim jest niski."""
    cfg, conn, okresy = _spolka_z_krotkim_rokiem(tmp_path, "tak")
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.zaliczka(cfg, conn, okres_id=okresy["nastepny"], miesiac="2028-03")
    assert blad.value.kod == "podatki.cit_art38ae_poza_programem"
    assert "ust. 3" in str(blad.value)


def test_ust_3_bez_podlegania_roku_krotkiego_nie_przenosi_stawki(tmp_path: Path):
    """Ta sama spółka z odpowiedzią „nie”: rok krotki nie podlega przepisowi, więc ust. 3 nie działa."""
    cfg, conn, okresy = _spolka_z_krotkim_rokiem(tmp_path, "nie")
    zaliczka = uslugi_cit.zaliczka(cfg, conn, okres_id=okresy["nastepny"], miesiac="2028-03")
    assert zaliczka.stawka == Decimal("0.19")


def test_zaliczka_2026_z_ksiegami_2025_ponad_prog_nie_pyta_o_art38ae(tmp_path: Path):
    """Przychód 2025 wynosi 250 mln zł, czyli ponad próg 210 mln zł (50 mln euro × 4,2). Przepis
    działa od roku rozpoczynającego się po 31.12.2026 (DU/2026/1584 art. 26), więc zaliczka za 2026
    idzie stawką 19 % bez kursu i bez odpowiedzi. Bez bramki daty program brałby kurs z 31.12.2025,
    którego nie ma, i odmawiałby z `podatki.cit_brak_kursu_art38ae`."""
    cfg, conn = _zaloz_spolke(tmp_path, date(2025, 1, 1))
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    _pierwszy_okres(conn, kontekst, date(2025, 1, 1), date(2025, 12, 31), "2025")
    okres_2026 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31)
    )
    _dopisz_przychod(conn, date(2025, 6, 15), Decimal("250000000"))
    _kartoteka_pozostala(conn, kontekst, date(2026, 1, 1))
    zaliczka = uslugi_cit.zaliczka(cfg, conn, okres_id=okres_2026, miesiac="2026-03")
    assert zaliczka.stawka == Decimal("0.19")


def _spolka_z_latami(tmp_path: Path, lata: list[tuple[date, date]], *, po_zmianie: tuple[date, ...] = ()):
    """Rok 2026 z przychodem 250 mln zł (ponad próg 210 mln zł = 50 mln euro × 4,2), potem kolejne okresy
    `lata` (od, do). `po_zmianie` wskazuje początki okresów, które są pierwszymi po zmianie roku obrotowego.
    Kartoteka od 2027 z odpowiedzią „tak”. Zwraca konfigurację, połączenie i id okresów z `lata`."""
    cfg, conn = _zaloz_spolke(tmp_path, date(2026, 1, 1))
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    okres_2026 = _pierwszy_okres(conn, kontekst, date(2026, 1, 1), date(2026, 12, 31), "2026")
    ids = [
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn, kontekst=kontekst, nazwa=f"{od.isoformat()}..{do.isoformat()}", data_od=od, data_do=do,
            podstawa="test: okres dłuższy niż 12 miesięcy", pierwszy_po_zmianie_roku=od in po_zmianie,
        )
        for od, do in lata
    ]
    _dopisz_przychod(conn, date(2026, 6, 15), Decimal("250000000"))
    _zapisz_kurs(conn, okres_2026)
    karta_id = _kartoteka_pozostala(conn, kontekst, date(2027, 1, 1))
    uslugi_cit.ustaw_dzialalnosc_art38ae(
        conn, kontekst=kontekst_testowy("odpowiedź"), profil_id=karta_id, odpowiedz="tak"
    )
    return cfg, conn, ids


def test_ust_3_rok_15_miesiecy_nie_przenosi_stawki_na_nastepny_rok(tmp_path: Path):
    """Rok 1.01.2027 do 31.03.2028 (15 miesięcy) podlega art. 38ae: przychód 2026 jest ponad próg, odpowiedź „tak”.
    Ust. 3 przenosi stawkę tylko z roku krótszego niż 12 kolejnych miesięcy, więc rok 1.04.2028 do 31.03.2029 nie
    dziedziczy jej: zaliczka idzie stawką 19 % (kartoteka pozostały) bez odmowy „ust. 3”. Przed poprawką program
    odmawiał przez rekurencję po roku 15-miesięcznym."""
    cfg, conn, ids = _spolka_z_latami(
        tmp_path,
        [(date(2027, 1, 1), date(2028, 3, 31)), (date(2028, 4, 1), date(2029, 3, 31))],
        po_zmianie=(date(2027, 1, 1),),
    )
    zaliczka = uslugi_cit.zaliczka(cfg, conn, okres_id=ids[1], miesiac="2028-06")
    assert zaliczka.stawka == Decimal("0.19")


def test_ust_3_dwa_lata_po_6_miesiecy_nie_przenosza_stawki_na_trzeci_rok(tmp_path: Path):
    """Lata 2027 H1 (6 miesięcy, odpowiedź „tak”) i 2027 H2 (6 miesięcy): drugi przenosi stawkę z pierwszego, bo
    łącznie trwa 6 miesięcy, czyli krócej niż 12, więc odmawia z „ust. 3”. Rok 2028 (12 miesięcy) nie dziedziczy:
    6 + 6 = 12 nie jest krócej niż 12, więc zaliczka idzie stawką 19 %. Przed poprawką program przenosił stawkę
    dalej, bo sprawdzał tylko długość roku poprzedniego, nie łączny okres."""
    cfg, conn, ids = _spolka_z_latami(
        tmp_path,
        [
            (date(2027, 1, 1), date(2027, 6, 30)),
            (date(2027, 7, 1), date(2027, 12, 31)),
            (date(2028, 1, 1), date(2028, 12, 31)),
        ],
    )
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.zaliczka(cfg, conn, okres_id=ids[1], miesiac="2027-09")
    assert "ust. 3" in str(blad.value)
    zaliczka = uslugi_cit.zaliczka(cfg, conn, okres_id=ids[2], miesiac="2028-06")
    assert zaliczka.stawka == Decimal("0.19")


def test_kurs_art38ae_roku_konczacego_sie_w_niedziele_pyta_o_piatek(tmp_path: Path):
    """Rok 2028 kończy się w niedzielę 31.12.2028, a tabela NBP tego dnia nie ma. Usługa ma zapytać o ostatni
    dzień roboczy, czyli piątek 29.12.2028 (art. 19 ust. 1 pkt 2 lit. a ustawy o CIT, kurs z ostatniego dnia
    roboczego roku). Ręcznie: 1.01.2028 był sobotą, rok ma 366 dni, 365 = 52 * 7 + 1, więc 31.12.2028 to
    sobota + 1 = niedziela, a dzień przed nią to piątek 29.12.2028. Regresja `dzien = okres.data_do` wysłałaby
    do NBP 2028-12-31 i ten test by ją złapał."""
    _cfg, conn = _zaloz_spolke(tmp_path, date(2026, 1, 1))
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 1, 1))
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=date(2026, 1, 1))
    okres_id = uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst,
        nazwa="2028",
        data_od=date(2028, 1, 1),
        data_do=date(2028, 12, 31),
    )
    zapytane: list[str] = []

    def odpowiedz(request: httpx.Request) -> httpx.Response:
        dzien = request.url.path.rstrip("/").rsplit("/", 1)[-1]
        zapytane.append(dzien)
        tresc = (
            '[{"table":"A","no":"250/A/NBP/2028","effectiveDate":"%s",'
            '"rates":[{"currency":"euro","code":"EUR","mid":4.2000}]}]' % dzien
        )
        return httpx.Response(200, text=tresc)

    with mock.patch.object(nbp, "_dzis", lambda: date.max):
        kurs = uslugi_cit.zapisz_kurs_roku_art38ae(
            conn,
            kontekst=kontekst_testowy("kurs NBP do progu art. 38ae"),
            okres_id=okres_id,
            client=httpx.Client(transport=httpx.MockTransport(odpowiedz)),
        )
    assert zapytane == ["2028-12-29"]
    assert kurs.dzien_kursu == date(2028, 12, 29)


def test_przychod_rowny_progowi_nie_pyta_o_dzialalnosc(spolka_2027):
    """Próg to 50 000 000 euro × 4,2 = 210 000 000 zł. Ustawa mówi „przekroczyła”, więc przychód równy progowi
    go nie przekracza: 19 % bez pytania. Ręcznie: 50 000 000 × 4,2000 × 12/12 = 210 000 000,00 zł."""
    cfg, conn, okresy, _ = spolka_2027
    _przychod_2026(conn, Decimal("210000000.00"))
    _zapisz_kurs(conn, okresy[2026])
    zaliczka = uslugi_cit.zaliczka(cfg, conn, okres_id=okresy[2027], miesiac="2027-03")
    assert zaliczka.stawka == Decimal("0.19")
    assert uslugi_cit.profil(conn, na_dzien=date(2027, 3, 31)).dzialalnosc_38ae is None


def test_przychod_o_grosz_ponad_prog_wymaga_odpowiedzi(spolka_2027):
    """210 000 000,01 zł przekracza próg 210 000 000,00 zł o grosz: program pyta, zanim policzy stawkę."""
    cfg, conn, okresy, _ = spolka_2027
    _przychod_2026(conn, Decimal("210000000.01"))
    _zapisz_kurs(conn, okresy[2026])
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.zaliczka(cfg, conn, okres_id=okresy[2027], miesiac="2027-03")
    assert blad.value.kod == "podatki.cit_brak_odpowiedzi_art38ae"


def _spolka_z_rokiem_15_miesiecy(tmp_path: Path, przychod: Decimal):
    """Rok poprzedni od 1.10.2025 do 31.12.2026 (15 pełnych miesięcy, z podstawą jak każdy okres dłuższy niż
    12 miesięcy), rok 2027 liczony, kartoteka pozostała. Zwraca konfigurację, połączenie i id okresów."""
    cfg, conn = _zaloz_spolke(tmp_path, date(2025, 10, 1))
    okresy = {}
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2025, 10, 1))
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=date(2025, 10, 1))
    okresy[2026] = uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst,
        nazwa="2025/2026",
        data_od=date(2025, 10, 1),
        data_do=date(2026, 12, 31),
        podstawa="test: pierwszy okres spółki od 1.10.2025, 15 miesięcy",
    )
    okresy[2027] = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31)
    )
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=date(2025, 10, 1),
        uchwala_data=date(2025, 9, 15),
        uchwala_oznaczenie="Uchwała nr 1/2025 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst,
        obowiazuje_od=date(2027, 1, 1),
        status_podatnika="pozostaly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="test: spółka pozostała",
    )
    _dopisz_przychod(conn, date(2026, 6, 15), przychod)
    _zapisz_kurs(conn, okresy[2026])
    return cfg, conn, okresy


@pytest.mark.parametrize("przychod", [Decimal("230000000.00"), Decimal("262500000.00")])
def test_rok_15_miesiecy_przychod_do_progu_262_5_mln_bez_pytania(tmp_path: Path, przychod: Decimal):
    """Próg roku 15-miesięcznego to 50 000 000 euro × 4,2 × 15/12 = 262 500 000 zł (ust. 6). Przychód 230 mln zł
    i przychód równy progowi nie przekraczają go: 19 % bez pytania. Gdyby próg liczono jak dla 12 miesięcy
    (210 mln zł), 230 mln zł przekroczyłoby go i program pytałby."""
    cfg, conn, okresy = _spolka_z_rokiem_15_miesiecy(tmp_path, przychod)
    zaliczka = uslugi_cit.zaliczka(cfg, conn, okres_id=okresy[2027], miesiac="2027-03")
    assert zaliczka.stawka == Decimal("0.19")
    assert uslugi_cit.profil(conn, na_dzien=date(2027, 3, 31)).dzialalnosc_38ae is None


def test_rok_15_miesiecy_ponad_262_5_mln_pyta_o_dzialalnosc(tmp_path: Path):
    """262 500 000,01 zł przekracza próg 15-miesięczny o grosz: program pyta, zanim policzy stawkę."""
    cfg, conn, okresy = _spolka_z_rokiem_15_miesiecy(tmp_path, Decimal("262500000.01"))
    with pytest.raises(PodatkiError) as blad:
        uslugi_cit.zaliczka(cfg, conn, okres_id=okresy[2027], miesiac="2027-03")
    assert blad.value.kod == "podatki.cit_brak_odpowiedzi_art38ae"
