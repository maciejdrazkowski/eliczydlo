"""Zawiązanie spółki z o.o.: terminy zgłoszenia i wkładów, odmowy usługi i reguły, jeden wpis dziennika na zapis.

Wartości oczekiwane są przepisane z opisu kroku N10-3-1 i z tekstu KSH (DU/2000/1037 t.j. 2024 poz. 18), a nie liczone
funkcjami testowanymi. Zegar testowy to 1.06.2027 w Warszawie, umowy są z 1.03.2027.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import baza, usluga_zapisy, usluga_zawiazanie, usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_zawiazanie import (
    CofnijZdarzenieSpolki,
    DaneTerminowWpisu,
    PokazZawiazanie,
    StanSpolki,
    WycofajZawiazanie,
    ZapiszUmoweSpolki,
    ZapiszWpisKrs,
    ZapiszZawiazanie,
)
from eliczydlo.moduly.rdzen.dane_zlozenia import FormaUmowy, PokazZdarzenia
from eliczydlo.moduly.rdzen.reguly_zawiazanie import TERMINY_WPISU
from eliczydlo.moduly.rdzen.usluga_spolka import dostepnosc
from eliczydlo.moduly.rdzen.usluga_zobowiazania import zobowiazania
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.okno import na_dzien
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import WARSZAWA, Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

_UMOWA = date(2027, 3, 1)
_ROK = Okres(date(2027, 1, 1), date(2027, 12, 31))
_SIEDZIBA = "Kraków, ul. Przykładowa 1"
_NIP = "1234563218"
_ROZPOCZECIE = date(2023, 1, 1)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "zawiazanie.sqlite")
    cechy = Cechy(
        forma=Forma.SPOLKA_ZOO,
        ksiega=Ksiega.KSIEGI_RACHUNKOWE,
        opodatkowanie=Opodatkowanie.CIT,
        vat=StatusVat.ZWOLNIONY,
    )
    firma = Firma(
        id="firma-zawiazania",
        nazwa="Przykładowa spółka",
        okresy=(OkresCech(okno=Okno(od=date(2023, 1, 1), do=None), cechy=cechy),),
    )
    zegar = Zegar(staly=datetime(2027, 6, 1, 12, 0, tzinfo=WARSZAWA))
    kontekst = replace(kontekst_testowy(conn), przepisy=wczytaj(), firma=firma, zegar=zegar)
    _zaloz_firme(kontekst)
    yield kontekst
    conn.close()


def _zaloz_firme(k: Kontekst) -> None:
    """Zakłada firmę tak jak `rdzen.firma_zaloz`: wiersz podmiotu i nazwę. Zawiązanie bierze firmę z `dane_firmy`."""
    with transakcja(k.conn):
        baza.wstaw_podmiot(k.conn, _NIP, _ROZPOCZECIE, k.zegar.teraz())
    usluga_zapisy.zmien_ustawienie(k, "firma.nazwa", "Przykładowa spółka", _ROZPOCZECIE)


def _umowa(k: Kontekst, forma: FormaUmowy = FormaUmowy.NOTARIALNA, dzien: date = _UMOWA) -> int:
    oplaty = Decimal("19.00") if forma is FormaUmowy.S24 else None
    wynik = usluga_zawiazanie.zapisz_umowe_spolki(
        k, ZapiszUmoweSpolki(dzien, forma, Decimal("5000.00"), Decimal("50.00"), oplaty)
    )
    return wynik.id


def _zawiazanie(
    umowa_id: int,
    *,
    zgloszono: date | None = None,
    podpisali_wszyscy: bool | None = None,
    oswiadczenie_dolaczono: bool | None = None,
) -> ZapiszZawiazanie:
    return ZapiszZawiazanie(
        umowa_id=umowa_id,
        siedziba=_SIEDZIBA,
        przedmiot="Usługi programistyczne",
        czas_oznaczony=False,
        czas_trwania=None,
        zgloszono=zgloszono,
        podpisali_wszyscy=podpisali_wszyscy,
        odmowa_prawomocna=None,
        wklady_wniesione=None,
        oswiadczenie=None,
        oswiadczenie_dolaczono=oswiadczenie_dolaczono,
    )


def _terminy_zgloszenia(k: Kontekst) -> tuple[date, ...]:
    return tuple(
        z.termin.dzien for z in zobowiazania(k, _ROK) if z.klucz == "rdzen.zgloszenie_spolki"
    )


# Przyjęcie: po zapisie umowy lista terminów pokazuje zgłoszenie, a po zgłoszeniu pozycja ma załatwienie.


def test_umowa_notarialna_daje_termin_po_6_miesiacach(k: Kontekst) -> None:
    _umowa(k)
    assert _terminy_zgloszenia(k) == (date(2027, 9, 1),)


def test_zgloszenie_zalatwia_pozycje_na_liscie(k: Kontekst) -> None:
    umowa_id = _umowa(k)
    usluga_zawiazanie.zapisz_zawiazanie(
        k, _zawiazanie(umowa_id, zgloszono=date(2027, 8, 20), podpisali_wszyscy=True)
    )
    pozycje = [z for z in zobowiazania(k, _ROK) if z.klucz == "rdzen.zgloszenie_spolki"]
    assert [z.zalatwiono for z in pozycje] == [date(2027, 8, 20)]


def test_umowa_s24_daje_termin_po_7_dniach(k: Kontekst) -> None:
    _umowa(k, FormaUmowy.S24)
    assert _terminy_zgloszenia(k) == (date(2027, 3, 8),)


def test_umowa_s24_w_sobote_daje_termin_na_poniedzialek(k: Kontekst) -> None:
    # Umowa w sobotę 2.01.2027: 7 dni to sobota 9.01, a art. 115 k.c. (przez art. 2 KSH) przesuwa na poniedziałek 11.01.
    umowa_id = _umowa(k, FormaUmowy.S24, date(2027, 1, 2))
    usluga_zawiazanie.zapisz_zawiazanie(k, _zawiazanie(umowa_id))
    termin = usluga_zawiazanie.zawiazanie(k, PokazZawiazanie()).obliczenie.termin("termin_zgloszenia")
    assert termin is not None
    assert termin.dzien == date(2027, 1, 11)


def test_umowa_s24_zgloszona_w_poniedzialek_i_wpisana_15_01_nie_jest_rozwiazana(k: Kontekst) -> None:
    # Przypadek z recenzji: termin 11.01.2027, zgłoszenie 11.01 i wpis 15.01 to zgłoszenie w terminie, więc umowa nie jest rozwiązana.
    umowa_id = _umowa(k, FormaUmowy.S24, date(2027, 1, 2))
    usluga_zawiazanie.zapisz_wpis_krs(k, ZapiszWpisKrs(date(2027, 1, 15)))
    usluga_zawiazanie.zapisz_zawiazanie(
        k,
        _zawiazanie(umowa_id, zgloszono=date(2027, 1, 11), podpisali_wszyscy=True, oswiadczenie_dolaczono=True),
    )
    assert usluga_zawiazanie.zawiazanie(k, PokazZawiazanie()).stan is StanSpolki.WPISANA


def test_umowa_notarialna_z_terminem_w_niedziele_daje_termin_na_poniedzialek(k: Kontekst) -> None:
    # Umowa 3.07.2026 plus 6 miesięcy to niedziela 3.01.2027, a art. 115 k.c. przesuwa termin na poniedziałek 4.01.2027.
    umowa_id = _umowa(k, FormaUmowy.NOTARIALNA, date(2026, 7, 3))
    usluga_zawiazanie.zapisz_zawiazanie(k, _zawiazanie(umowa_id))
    termin = usluga_zawiazanie.zawiazanie(k, PokazZawiazanie()).obliczenie.termin("termin_zgloszenia")
    assert termin is not None
    assert termin.dzien == date(2027, 1, 4)


def test_dziennik_ma_jeden_wpis_na_zapis(k: Kontekst) -> None:
    umowa_id = _umowa(k)
    wynik = usluga_zawiazanie.zapisz_zawiazanie(k, _zawiazanie(umowa_id, podpisali_wszyscy=None))
    assert len(dziennik.wpisy_wiersza(k.conn, "zawiazanie_spolki", wynik.id)) == 1


def test_zapis_zawiazania_zapisuje_siedzibe_okna(k: Kontekst) -> None:
    umowa_id = _umowa(k)
    usluga_zawiazanie.zapisz_zawiazanie(k, _zawiazanie(umowa_id))
    okno = na_dzien(k.conn, "dane_spolki", _UMOWA)
    assert okno is not None
    assert okno["siedziba"] == _SIEDZIBA
    assert usluga_zawiazanie.zawiazanie(k, PokazZawiazanie()).stan is StanSpolki.W_ORGANIZACJI


def test_wklady_s24_po_wpisie_maja_termin_po_7_dniach(k: Kontekst) -> None:
    umowa_id = _umowa(k, FormaUmowy.S24)
    usluga_zawiazanie.zapisz_wpis_krs(k, ZapiszWpisKrs(date(2027, 4, 1)))
    usluga_zawiazanie.zapisz_zawiazanie(
        k,
        _zawiazanie(umowa_id, zgloszono=date(2027, 3, 5), podpisali_wszyscy=True, oswiadczenie_dolaczono=False),
    )
    terminy = {z.klucz: z.termin.dzien for z in zobowiazania(k, _ROK)}
    assert terminy["rdzen.wklady_s24"] == date(2027, 4, 8)
    assert terminy["rdzen.oswiadczenie_wkladow"] == date(2027, 4, 8)


def test_oswiadczenie_dolaczone_do_zgloszenia_nie_ma_terminu(k: Kontekst) -> None:
    # Art. 167 § 4 pkt 3 KSH: oświadczenie złożone razem ze zgłoszeniem nie ma osobnego terminu.
    umowa_id = _umowa(k, FormaUmowy.S24)
    usluga_zawiazanie.zapisz_wpis_krs(k, ZapiszWpisKrs(date(2027, 4, 1)))
    usluga_zawiazanie.zapisz_zawiazanie(
        k,
        _zawiazanie(umowa_id, zgloszono=date(2027, 3, 5), podpisali_wszyscy=True, oswiadczenie_dolaczono=True),
    )
    wynik = usluga_zawiazanie.zawiazanie(k, PokazZawiazanie())
    assert wynik.obliczenie.ustalenie("oswiadczenie_przy_zgloszeniu").wartosc is True
    assert wynik.obliczenie.termin("termin_oswiadczenia") is None
    assert "rdzen.oswiadczenie_wkladow" not in {z.klucz for z in zobowiazania(k, _ROK)}


def test_oswiadczenie_niedolaczone_ma_termin_7_dni_od_wpisu(k: Kontekst) -> None:
    # Art. 167 § 5 pkt 1 KSH: bez dołączenia oświadczenie składa się w 7 dni od wpisu, także gdy wkłady były wcześniej.
    umowa_id = _umowa(k, FormaUmowy.S24)
    usluga_zawiazanie.zapisz_wpis_krs(k, ZapiszWpisKrs(date(2027, 4, 1)))
    usluga_zawiazanie.zapisz_zawiazanie(
        k,
        _zawiazanie(umowa_id, zgloszono=date(2027, 3, 5), podpisali_wszyscy=True, oswiadczenie_dolaczono=False),
    )
    wynik = usluga_zawiazanie.zawiazanie(k, PokazZawiazanie())
    assert wynik.obliczenie.ustalenie("oswiadczenie_przy_zgloszeniu").wartosc is False
    assert wynik.obliczenie.termin("termin_oswiadczenia").dzien == date(2027, 4, 8)


def test_brak_odpowiedzi_o_dolaczeniu_przy_wzorcu_z_wpisem_odmowa(k: Kontekst) -> None:
    umowa_id = _umowa(k, FormaUmowy.S24)
    usluga_zawiazanie.zapisz_wpis_krs(k, ZapiszWpisKrs(date(2027, 4, 1)))
    with pytest.raises(Odmowa) as blad:
        usluga_zawiazanie.zapisz_zawiazanie(
            k, _zawiazanie(umowa_id, zgloszono=date(2027, 3, 5), podpisali_wszyscy=True)
        )
    assert blad.value.kod == "rdzen.oswiadczenie_brak_odpowiedzi"
    assert blad.value.pole == "oswiadczenie_dolaczono"


def _terminy_wpisu(k: Kontekst, forma: FormaUmowy, wpis: date):
    return policz(
        TERMINY_WPISU,
        DaneTerminowWpisu(forma=forma, wpis=wpis),
        cechy=k.firma.na_dzien(wpis),
        na_dzien=wpis,
        przepisy=k.przepisy,
    )


def test_przy_wzorcu_wklady_i_oswiadczenie_maja_termin_7_dni(k: Kontekst) -> None:
    wynik = _terminy_wpisu(k, FormaUmowy.S24, date(2027, 4, 1))
    assert wynik.termin("termin_wkladow").dzien == date(2027, 4, 8)
    assert wynik.termin("termin_oswiadczenia").dzien == date(2027, 4, 8)


def test_przy_akcie_notarialnym_wklady_i_oswiadczenie_nie_maja_terminu(k: Kontekst) -> None:
    # Art. 158 § 1(1) i art. 167 § 4 KSH dotyczą tylko umowy przy wzorcu, więc przy akcie notarialnym terminów nie ma.
    wynik = _terminy_wpisu(k, FormaUmowy.NOTARIALNA, date(2027, 4, 1))
    assert wynik.termin("termin_wkladow") is None
    assert wynik.termin("termin_oswiadczenia") is None
    assert wynik.ustalenie("wklady_przy_wzorcu").wartosc is False


def test_przy_akcie_notarialnym_lista_nie_pokazuje_wkladow(k: Kontekst) -> None:
    umowa_id = _umowa(k)
    usluga_zawiazanie.zapisz_wpis_krs(k, ZapiszWpisKrs(date(2027, 4, 1)))
    usluga_zawiazanie.zapisz_zawiazanie(
        k, _zawiazanie(umowa_id, zgloszono=date(2027, 3, 5), podpisali_wszyscy=True)
    )
    klucze = {z.klucz for z in zobowiazania(k, _ROK)}
    assert "rdzen.wklady_s24" not in klucze
    assert "rdzen.oswiadczenie_wkladow" not in klucze


# Odmowy usługi i reguły: każdy kod z opisu ma test.


def test_umowa_juz_jest_odmowa(k: Kontekst) -> None:
    _umowa(k)
    with pytest.raises(Odmowa) as blad:
        _umowa(k)
    assert blad.value.kod == "rdzen.umowa_spolki_juz_jest"


def test_wpis_juz_jest_odmowa(k: Kontekst) -> None:
    usluga_zawiazanie.zapisz_wpis_krs(k, ZapiszWpisKrs(date(2027, 3, 10)))
    with pytest.raises(Odmowa) as blad:
        usluga_zawiazanie.zapisz_wpis_krs(k, ZapiszWpisKrs(date(2027, 3, 11)))
    assert blad.value.kod == "rdzen.wpis_krs_juz_jest"


def test_wpis_przed_umowa_odmowa(k: Kontekst) -> None:
    _umowa(k)
    with pytest.raises(Odmowa) as blad:
        usluga_zawiazanie.zapisz_wpis_krs(k, ZapiszWpisKrs(date(2027, 2, 28)))
    assert blad.value.kod == "rdzen.wpis_przed_umowa"


def test_wpis_bez_umowy_sie_zapisuje(k: Kontekst) -> None:
    wynik = usluga_zawiazanie.zapisz_wpis_krs(k, ZapiszWpisKrs(date(2020, 1, 15)))
    assert wynik.id > 0


def test_zdarzenie_z_przyszlosci_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _umowa(k, dzien=date(2027, 6, 2))
    assert blad.value.kod == "rdzen.zdarzenie_z_przyszlosci"


def test_umowa_ma_zawiazanie_odmowa_przy_cofnieciu(k: Kontekst) -> None:
    umowa_id = _umowa(k)
    usluga_zawiazanie.zapisz_zawiazanie(k, _zawiazanie(umowa_id))
    with pytest.raises(Odmowa) as blad:
        usluga_zawiazanie.cofnij_zdarzenie_spolki(k, CofnijZdarzenieSpolki(umowa_id, "Pomyłka"))
    assert blad.value.kod == "rdzen.umowa_ma_zawiazanie"


def test_umowa_z_zawiazaniem_nie_do_wycofania_z_listy_zdarzen(k: Kontekst) -> None:
    # Wycofanie z listy zdarzeń firmy idzie tą samą odmową co zdarzenia spółki, więc dane zawiązania nie zostają bez umowy.
    umowa_id = _umowa(k)
    zawiazanie_id = usluga_zawiazanie.zapisz_zawiazanie(k, _zawiazanie(umowa_id)).id
    wiersze = {w.id: w for w in usluga_zlozenia.lista_zdarzen(k, PokazZdarzenia()).wiersze}
    assert wiersze[umowa_id].wolno_wycofac is False
    assert wiersze[umowa_id].powod_blokady == "Do tej umowy są zapisane dane zawiązania."
    with pytest.raises(Odmowa) as blad:
        usluga_zlozenia.zdarzenie_do_wycofania(k, umowa_id)
    assert (blad.value.kod, blad.value.pole) == ("rdzen.umowa_ma_zawiazanie", "zdarzenie_id")

    usluga_zawiazanie.wycofaj_zawiazanie(k, WycofajZawiazanie(zawiazanie_id, "Pomyłka"))
    wiersze = {w.id: w for w in usluga_zlozenia.lista_zdarzen(k, PokazZdarzenia()).wiersze}
    assert wiersze[umowa_id].wolno_wycofac is True
    assert usluga_zlozenia.zdarzenie_do_wycofania(k, umowa_id).id == umowa_id


def test_zgloszenie_przed_umowa_odmowa(k: Kontekst) -> None:
    umowa_id = _umowa(k)
    with pytest.raises(Odmowa) as blad:
        usluga_zawiazanie.zapisz_zawiazanie(
            k, _zawiazanie(umowa_id, zgloszono=date(2027, 2, 27), podpisali_wszyscy=True)
        )
    assert blad.value.kod == "rdzen.zgloszenie_przed_umowa"


def test_zgloszenie_bez_podpisow_odmowa(k: Kontekst) -> None:
    umowa_id = _umowa(k)
    with pytest.raises(Odmowa) as blad:
        usluga_zawiazanie.zapisz_zawiazanie(k, _zawiazanie(umowa_id, zgloszono=date(2027, 3, 5)))
    assert blad.value.kod == "rdzen.zgloszenie_bez_podpisow"


def test_wpis_po_rozwiazaniu_odmowa(k: Kontekst) -> None:
    umowa_id = _umowa(k)
    usluga_zawiazanie.zapisz_wpis_krs(k, ZapiszWpisKrs(date(2027, 5, 1)))
    with pytest.raises(Odmowa) as blad:
        usluga_zawiazanie.zapisz_zawiazanie(
            k, _zawiazanie(umowa_id, zgloszono=date(2027, 9, 2), podpisali_wszyscy=True)
        )
    assert blad.value.kod == "rdzen.wpis_po_rozwiazaniu"


def test_brak_umowy_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_zawiazanie.zapisz_zawiazanie(k, _zawiazanie(99))
    assert blad.value.kod == "rdzen.brak_umowy_spolki"


def test_brak_zawiazania_odmowa(k: Kontekst) -> None:
    _umowa(k)
    with pytest.raises(Odmowa) as blad:
        usluga_zawiazanie.wycofaj_zawiazanie(k, WycofajZawiazanie(1, "Brak"))
    assert blad.value.kod == "rdzen.zawiazanie_nie_ma"


def test_cofniecie_nieistniejacego_zdarzenia_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga_zawiazanie.cofnij_zdarzenie_spolki(k, CofnijZdarzenieSpolki(5, "Brak"))
    assert blad.value.kod == "rdzen.zdarzenia_nie_ma"


def test_umowa_przed_5_grudnia_2023_bez_reguly(k: Kontekst) -> None:
    umowa_id = _umowa(k, dzien=date(2023, 12, 4))
    with pytest.raises(Odmowa) as blad:
        usluga_zawiazanie.zapisz_zawiazanie(k, _zawiazanie(umowa_id))
    assert blad.value.kod == "przepisy.brak_reguly"


def test_jdg_nie_ma_zawiazania_odmowa_tylko_spolka(k: Kontekst) -> None:
    jdg = Firma(
        id="jdg",
        nazwa="Jednoosobowa",
        okresy=(
            OkresCech(
                okno=Okno(od=date(2023, 1, 1), do=None),
                cechy=Cechy(
                    forma=Forma.JDG,
                    ksiega=Ksiega.KPIR,
                    opodatkowanie=Opodatkowanie.SKALA,
                    vat=StatusVat.ZWOLNIONY,
                ),
            ),
        ),
    )
    wynik = dostepnosc(replace(k, firma=jdg), _UMOWA)
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "rdzen.tylko_spolka_zoo"


def test_umowa_z_wczesniejsza_data_po_cofnieciu_pozniejszej_zapisuje_zawiazanie(k: Kontekst) -> None:
    # Przypadek z recenzji: umowa z 10.03 (pomyłka), cofnięcie zawiązania i umowy, umowa z 1.03 i zapis zawiązania.
    # Okna danych spółki z 10.03 nie da się usunąć, więc wynik ma uwagę z dniem, od którego ono działa.
    pomylka_id = _umowa(k, FormaUmowy.NOTARIALNA, date(2027, 3, 10))
    zawiazanie_id = usluga_zawiazanie.zapisz_zawiazanie(k, _zawiazanie(pomylka_id)).id
    usluga_zawiazanie.wycofaj_zawiazanie(k, WycofajZawiazanie(id=zawiazanie_id, powod="Pomyłka w dacie."))
    usluga_zawiazanie.cofnij_zdarzenie_spolki(k, CofnijZdarzenieSpolki(pomylka_id, "Pomyłka w dacie."))
    poprawna_id = _umowa(k, FormaUmowy.NOTARIALNA, _UMOWA)

    wynik = usluga_zawiazanie.zapisz_zawiazanie(k, _zawiazanie(poprawna_id))

    assert wynik.uwagi[0] == (
        "Od 10.03.2027 nadal obowiązują późniejsze dane spółki, których ten zapis nie zmienił. Sprawdź je."
    )

