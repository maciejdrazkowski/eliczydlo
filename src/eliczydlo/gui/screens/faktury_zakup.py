"""Ekran Faktury zakupu (wiersz 4):
lista faktur pobranych z KSeF, pull na żądanie z raportem "co nowego",
zaksięgowanie do KPIR przez `uslugi`, podgląd XML.

Wątek interfejsu (ten moduł) NIGDY nie dotyka bazy — pobranie listy,
pull z KSeF i zaksięgowanie idą przez `self._kontekst.wyslij`
(kolejka do wątku roboczego, ze znacznikiem podmiotu — patrz
`gui.dialogi.PowlokaEkranu`), ten sam wzorzec co
`screens.faktury_sprzedaz.EkranFakturySprzedazy`."""

from __future__ import annotations

from functools import partial
import httpx
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.bledy import BazaError, KonfiguracjaError, NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.dialogi_vat_kasowy import ZaplataKasowaDialog
from eliczydlo.gui.dialogi_ksef import (
    CallOffDialog,
    DokumentWewnetrznyDialog,
    CallOffZdarzenieDialog,
    PrzemieszczenieDialog,
    PrzemieszczenieDowodDialog,
    PrzemieszczenieStawkaDialog,
    AdresDostawcyDialog,
    OdliczenieImportuDialog,
    PobierzZKSeFDialog,
    PominFaktureZakupuDialog,
    RaportPullDialog,
    RegulaZakupuDialog,
    UzupelnijKursZakupuDialog,
    ZapiszKursOryginaluKorektyDialog,
    ZadekretujFaktureZakupuDialog,
    ZaksiegujZakupDialog,
    ZakupZagranicznyDialog,
)
from eliczydlo.gui.model_faktur_zakupu import ModelFakturZakupu
from eliczydlo.gui.pliki_zdalne import PobieraczPlikow
from eliczydlo.gui.powloka import (
    STAN_INFORMACJA,
    STAN_WYMAGA_UWAGI,
    NakladkaZajetosci,
    PustyStan,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.uklady import RzadZawijany, uklad_przewijany
from eliczydlo.gui.watek_bazy import Polecenie, WatekBazy
from eliczydlo.gui.watek_zdalny import potwierdzone_w_dialogu
from eliczydlo.kpir.reguly import (
    POWOD_BRAK_PROGU,
    PropozycjaReguly,
    RegulaZakupu,
    jednakowe_decyzje,
    opis_decyzji,
    zdanie_wylaczenia_propozycji,
)
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe
from eliczydlo.uslugi.vat_rr import (
    WierszRolnika,
    WierszRR,
    WynikCofnieciaZaplatyRR,
    WynikKorektyRR,
    WynikRR,
    WynikRozliczeniaKorektyRR,
    WynikZaplatyRR,
)

_POL_LISTA = "faktury_zakupu_lista"
_POL_PULL = "faktury_zakupu_pull"
_POL_ZBIORCZE = "faktury_zakupu_zbiorcze"
_POL_ZAKSIEGUJ = "faktury_zakupu_zaksieguj"
_POL_KURS = "faktury_zakupu_kurs"
_POL_KURS_ORYGINALU = "faktury_zakupu_kurs_oryginalu"
_POL_ZADEKRETUJ = "faktury_zakupu_zadekretuj"
_POL_POMIN = "faktury_zakupu_pomin"
_POL_REPREZENTACJA = "faktury_zakupu_reprezentacja"
_POL_ZAGRANICZNY = "faktury_zakupu_zagraniczny"
_POL_ODLICZENIE_IMPORTU = "faktury_zakupu_odliczenie_importu"
_POL_ADRES_DOSTAWCY = "faktury_zakupu_adres_dostawcy"
_POL_WEWNETRZNY = "faktury_zakupu_dokument_wewnetrzny"
_POL_ANULUJ_WEWNETRZNY = "faktury_zakupu_anuluj_dokument_wewnetrzny"
_POL_ANULUJ_PRZEMIESZCZENIE = "faktury_zakupu_anuluj_przemieszczenie"
_POL_DOWOD_PRZEMIESZCZENIA = "faktury_zakupu_dowod_przemieszczenia"
_POL_STAWKA_PRZEMIESZCZENIA = "faktury_zakupu_stawka_przemieszczenia"
_POL_ANULUJ_CALL_OFF = "faktury_zakupu_anuluj_call_off"
_POL_ANULUJ_ZDARZENIE_CALL_OFF = "faktury_zakupu_anuluj_zdarzenie_call_off"
_POL_WYCOFAJ_DOSTAWE_ART17 = "faktury_zakupu_wycofaj_dostawe_art17"
_POL_WYCOFAJ_IMPORT_USLUG = "faktury_zakupu_wycofaj_import_uslug"


def _tytul_wycofania(id_polecenia: str) -> str:
    return "Wycofanie importu usług" if id_polecenia == _POL_WYCOFAJ_IMPORT_USLUG else "Wycofanie dostawy z art. 17"


def _rodzaj_wycofania(id_polecenia: str) -> str:
    return polecenia.RODZAJ_IMPORT_USLUG if id_polecenia == _POL_WYCOFAJ_IMPORT_USLUG else polecenia.RODZAJ_DOSTAWA_ART17


def tresc_pytania_wycofania(*, import_uslug: bool, numer: str, data: str) -> str:
    """Pytanie tak/nie przed wycofaniem zakupu spoza KSeF. Import usług nie jest dostawą z art. 17, a wiersze rejestru VAT
    dostają znacznik tylko wtedy, gdy są (podatnik nieczynny ich nie ma), więc pytanie mówi o nich warunkowo."""
    rodzaj = "import usług" if import_uslug else "dostawę z art. 17"
    return (
        f"Wycofać {rodzaj} z faktury {numer} ze storno kosztu w miesiącu {data}? "
        "Wiersze rejestru VAT, jeśli są, dostają znacznik anulowania i wypadają z JPK. Cofnięcia nie ma."
    )
_POL_ZAMKNIJ_WYLACZENIE = "faktury_zakupu_zamknij_wylaczenie"
_POL_USTANIE_WYLACZENIA = "faktury_zakupu_ustanie_wylaczenia"
_POL_OTWARTE_WYLACZENIA = "faktury_zakupu_otwarte_wylaczenia"
_POL_PRZEMIESZCZENIE = "faktury_zakupu_przemieszczenie"
_POL_CALL_OFF = "faktury_zakupu_call_off"
_POL_CALL_OFF_ZDARZENIE = "faktury_zakupu_call_off_zdarzenie"
_POL_CALL_OFF_LISTA = "faktury_zakupu_call_off_lista"
_POL_CALL_OFF_ZDARZENIA_LISTA = "faktury_zakupu_call_off_zdarzenia_lista"
_POL_ZAPLATA_KASOWA = "faktury_zakupu_zaplata_kasowa"
_POL_PODZIAL_KORYGOWANIA = "faktury_zakupu_podzial_korekty"
_POL_RR_ROLNIK = "faktury_zakupu_rr_rolnik"
_POL_RR_ZMIEN_ROLNIKA = "faktury_zakupu_rr_zmien_rolnika"
_POL_RR_WYSTAW = "faktury_zakupu_rr_wystaw"
_POL_RR_ZAPLAC = "faktury_zakupu_rr_zaplac"
_POL_RR_KOREKTA = "faktury_zakupu_rr_korekta"
_POL_RR_COFNIJ_ZAPLATE = "faktury_zakupu_rr_cofnij_zaplate"
_POL_RR_ROZLICZ_KOREKTE = "faktury_zakupu_rr_rozlicz_korekte"
_POL_RR_LISTA = "faktury_zakupu_rr_lista"
_POL_RR_ROLNICY = "faktury_zakupu_rr_rolnicy"
_POL_RR_PDF = "faktury_zakupu_rr_pdf"
_POL_REGULY = "faktury_zakupu_reguly"
_POL_PODPOWIEDZ_REGULY = "faktury_zakupu_podpowiedz_reguly"
_POL_PROPOZYCJE_REGUL = "faktury_zakupu_propozycje_regul"
_POL_REGULA_DODAJ = "faktury_zakupu_regula_dodaj"
_POL_REGULA_USUN = "faktury_zakupu_regula_usun"
_POL_PROPOZYCJA_ODRZUC = "faktury_zakupu_propozycja_odrzuc"

#: Polecenia, które zajmują ekran (`_ustaw_zajety(True)`) i muszą go zwolnić także wtedy, gdy
#: usługa odmówi. Jedna krotka dla rejestracji w routerze i dla zdjęcia zajętości w `_blad`:
#: dwie osobne listy rozjechały się i zostawiały ekran zablokowany po odmowie.
_POLECENIA_ZAJMUJACE = (
    _POL_PULL,
    _POL_ZAKSIEGUJ,
    _POL_KURS,
    _POL_KURS_ORYGINALU,
    _POL_ZADEKRETUJ,
    _POL_POMIN,
    _POL_REPREZENTACJA,
    _POL_ZAGRANICZNY,
    _POL_ODLICZENIE_IMPORTU,
    _POL_ADRES_DOSTAWCY,
    _POL_PODPOWIEDZ_REGULY,
    _POL_REGULA_DODAJ,
    _POL_REGULA_USUN,
    _POL_PROPOZYCJA_ODRZUC,
    _POL_WEWNETRZNY,
    _POL_ANULUJ_WEWNETRZNY,
    _POL_ANULUJ_PRZEMIESZCZENIE,
    _POL_DOWOD_PRZEMIESZCZENIA,
    _POL_STAWKA_PRZEMIESZCZENIA,
    _POL_WYCOFAJ_DOSTAWE_ART17,
    _POL_WYCOFAJ_IMPORT_USLUG,
    _POL_ANULUJ_CALL_OFF,
    _POL_ANULUJ_ZDARZENIE_CALL_OFF,
    _POL_ZAMKNIJ_WYLACZENIE,
    _POL_USTANIE_WYLACZENIA,
    _POL_OTWARTE_WYLACZENIA,
    _POL_PRZEMIESZCZENIE,
    _POL_CALL_OFF,
    _POL_CALL_OFF_ZDARZENIE,
    _POL_CALL_OFF_LISTA,
    _POL_CALL_OFF_ZDARZENIA_LISTA,
    _POL_ZAPLATA_KASOWA,
    _POL_PODZIAL_KORYGOWANIA,
    _POL_RR_ROLNIK,
    _POL_RR_ZMIEN_ROLNIKA,
    _POL_RR_WYSTAW,
    _POL_RR_ZAPLAC,
    _POL_RR_KOREKTA,
    _POL_RR_COFNIJ_ZAPLATE,
    _POL_RR_ROZLICZ_KOREKTE,
    _POL_RR_PDF,
)

#: Etykiety JEDNEGO przycisku przełączającego (nie dwóch obok siebie).
#: Droga powrotna musi być w oknie: ekran, który wchodzi w stan i sam
#: z niego nie wychodzi, zmusza właściciela do otwarcia konsoli po
#: pomyłkowym kliknięciu — reguła 4 działa w obie strony.
_ETYKIETA_POMIN = "Nie księguję"
_KOLUMNY_REGUL = ("NIP sprzedawcy", "Podpowiedź")
_KOLUMNY_PROPOZYCJI_REGUL = ("Sprzedawca", "NIP", "Powtarzająca się decyzja", "Decyzji")
_KOLUMNY_RR = ("Numer", "Wystawiona", "Rolnik", "Netto", "Zwrot", "Brutto", "Zapłata")


def tytul_propozycji_regul(prog: int | None) -> str:
    """Nagłówek tabeli propozycji. Liczba po dwukropku stoi w mianowniku, więc odmiana jest w `jednakowe_decyzje`."""
    if prog is None:
        return zdanie_wylaczenia_propozycji(POWOD_BRAK_PROGU)
    return f"Propozycje reguł (próg: {jednakowe_decyzje(prog)})"


_ETYKIETA_COFNIJ = "Jednak księguję"

#: Kolumna "Sprzedawca" (indeks 2 — patrz `ModelFakturZakupu._NAGLOWKI`)
#: ma stałą szerokość, a nie resztę miejsca: nazwa sprzedawcy jest najdłuższą
#: treścią tabeli, a rozciągana kolumna przy pozostałych dopasowanych do treści
#: ściskała się do kilkunastu pikseli (ten sam wzorzec co `EkranFakturySprzedazy`).
_KOLUMNA_SPRZEDAWCY = 2
_SZEROKOSC_SPRZEDAWCY = 200


class EkranFakturyZakupu(QWidget):
    def __init__(
        self,
        cfg: Konfiguracja,
        watek: WatekBazy,
        stan: StanAplikacji,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        #: Tryb zdalny: XML leży na serwerze i jest pobierany przed otwarciem.
        self._pobieracz = PobieraczPlikow(watek, self) if watek.tryb_zdalny else None
        #: Powłoka okna — wiązana LENIWIE, przy pierwszym
        #: zleceniu (patrz `dialogi.PowlokaEkranu`). Od tej pory każde
        #: zlecenie idzie przez `self._kontekst.wyslij(self._watek, ...)`
        #: zamiast `self._watek.wykonaj`, a każda odpowiedź jest
        #: sprawdzana `przyjmij` — inaczej wynik zlecony dla podmiotu A
        #: wpadałby na ekran opisany podmiotem B.
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )
        self._stan = stan
        #: Stan 6 (usługa zewnętrzna niedostępna)
        #: — KSeF nie odpowiada na PULL. Dane lokalne (tabela
        #: niżej) zostają widoczne i użyteczne; wyszarza się WYŁĄCZNIE
        #: przycisk, który wymaga sieci. Zdejmowane przez `odswiez`
        #: (gest „spróbuj ponownie" z komunikatu) i przez udany PULL.
        self._siec_niedostepna = False
        #: Lista pusta wg ostatniego wyniku `_POL_LISTA` — patrz
        #: `_pokaz_pusto_lub_nie`/`_odswiez_widocznosc_stanow`. Trzymana
        # osobno od widoczności widżetu: (bramka
        #: „drugi_bloków-naraz") wymaga, żeby stan 6 mógł ZDECYDOWAĆ o
        #: chowaniu stanu 3 niezależnie od tego, czy lista naprawdę jest
        #: pusta.
        self._lista_pusta = False
        #: Zlecenie w locie — jedyny stan przycisków, którego nie da się
        #: odczytać z modelu ani z zaznaczenia, więc jako jedyny jest
        #: PAMIĘTANY. Reszta stanu przycisków jest wyliczana za każdym
        #: razem, patrz `_ustaw_stan_przyciskow`.
        self._zajety = False
        #: Reguły i propozycje reguł ostatniego `odswiez` — reguła dla
        #: zaznaczonej faktury wypełnia dialog księgowania (podpowiedź,
        #: nie decyzja). Uzupełniane przez `_POL_REGULY`/`_POL_PROPOZYCJE_
        #: REGUL`, nigdy z domysłu.
        self._reguly: tuple[RegulaZakupu, ...] = ()
        self._propozycje_regul: tuple[PropozycjaReguly, ...] = ()
        #: Faktury VAT RR i rolnicy ostatniego `odswiez` (tabela RR, wybór rolnika w dialogu wystawienia).
        self._wiersze_rr: tuple[WierszRR, ...] = ()
        self._rolnicy: tuple[WierszRolnika, ...] = ()
        #: Faktura czekająca na podpowiedź reguły przed otwarciem dialogu „Zaksięguj”.
        self._wiersz_do_zaksiegowania: object | None = None
        self._zajety = False

        # `naglowek_ekranu` (rola `tytul-ekranu`) zamiast
        # gołego `QLabel` + `<h2>` w `setText` niżej — stopień, grubość
        # i kolor tytułu mają brać się ze `styl.qss`, nie z domyślnej
        # skali HTML Qt.
        self._naglowek = naglowek_ekranu()
        self._model = ModelFakturZakupu()
        self._tabela = QTableView()
        self._tabela.setModel(self._model)
        # Ekran przewija się w całości (`uklad_przewijany`), więc tabela trzyma wysokość do czytania.
        self._tabela.setMinimumHeight(200)
        # Wygląd wspólny dla KAŻDEJ tabeli programu — patrz
        # `powloka.zastosuj_wyglad_tabeli`. Wołane PRZED nadaniem trybów
        # zmiany szerokości poszczególnym kolumnom, bo ustawia domyślny
        # tryb dla całego nagłówka; pętla niżej go nadpisuje.
        zastosuj_wyglad_tabeli(self._tabela)
        naglowek_tabeli = self._tabela.horizontalHeader()
        for kolumna in range(self._model.columnCount()):
            if kolumna == _KOLUMNA_SPRZEDAWCY:
                naglowek_tabeli.setSectionResizeMode(kolumna, QHeaderView.ResizeMode.Interactive)
                naglowek_tabeli.resizeSection(kolumna, _SZEROKOSC_SPRZEDAWCY)
            else:
                naglowek_tabeli.setSectionResizeMode(kolumna, QHeaderView.ResizeMode.ResizeToContents)

        self._przycisk_pobierz = QPushButton("Pobierz z KSeF")
        self._przycisk_zaksieguj = QPushButton("Zaksięguj do KPIR")
        self._przycisk_zaksieguj.setEnabled(False)
        self._przycisk_zadekretuj = QPushButton("Zadekretuj")
        self._przycisk_zadekretuj.setEnabled(False)
        # Faktura w walucie bez kursu NBP nie wejdzie do KPiR; kurs uzupełnia człowiek albo worker z NBP.
        self._przycisk_kurs = QPushButton("Uzupełnij kurs")
        self._przycisk_kurs.setEnabled(False)
        # Korekta w walucie przelicza się po kursie faktury pierwotnej; gdy jej nie ma w programie, kurs wpisuje człowiek.
        self._przycisk_kurs_oryginalu = QPushButton("Kurs oryginału korekty")
        self._przycisk_kurs_oryginalu.setEnabled(False)
        # Reguła 4 w obie strony: jeden podmiot widzi
        # WYŁĄCZNIE przycisk swojego toru księgowego. KPIR i dekret to
        # dwie różne funkcje usługowe (`uslugi.kpir` kontra
        # `uslugi.ksiegi_dokumenty`) i dwie różne bramy — pokazanie obu
        # naraz pozwoliłoby kliknąć przycisk cudzego toru.
        self._ksiegi_handlowe = prowadzi_ksiegi_handlowe(cfg)
        self._przycisk_zaksieguj.setVisible(not self._ksiegi_handlowe)
        self._przycisk_zadekretuj.setVisible(self._ksiegi_handlowe)
        self._przycisk_zagraniczny = QPushButton("Dodaj fakturę zagraniczną")
        self._przycisk_odliczenie_importu = QPushButton("Prawo do odliczenia importu")
        self._przycisk_adres_dostawcy = QPushButton("Adres dostawcy…")
        self._przycisk_wewnetrzny = QPushButton("Dokument wewnętrzny (VAT)")
        self._przycisk_anuluj_wewnetrzny = QPushButton("Anuluj dokument wewnętrzny…")
        self._przycisk_anuluj_przemieszczenie = QPushButton("Anuluj przemieszczenie…")
        self._przycisk_dowod_przemieszczenia = QPushButton("Dowód wywozu przemieszczenia…")
        self._przycisk_stawka_przemieszczenia = QPushButton("Stawka krajowa przemieszczenia…")
        self._przycisk_anuluj_call_off = QPushButton("Anuluj wysyłkę call-off…")
        self._przycisk_wycofaj_dostawe_art17 = QPushButton("Wycofaj dostawę art. 17…")
        self._przycisk_wycofaj_import_uslug = QPushButton("Wycofaj import usług…")
        self._przycisk_anuluj_zdarzenie_call_off = QPushButton("Anuluj przejęcie albo powrót call-off…")
        #: Wycofanie czekające na potwierdzenie storna w innym roku: (id faktury, data, powód).
        self._wycofanie_czeka: tuple[int, str, str] | None = None
        self._wycofanie_pol: str = _POL_WYCOFAJ_DOSTAWE_ART17
        self._przycisk_powrot_wylaczenia = QPushButton("Powrót towaru z wyłączenia…")
        self._przycisk_ustanie_wylaczenia = QPushButton("Ustanie wyłączenia (WDT)…")
        self._przycisk_otwarte_wylaczenia = QPushButton("Otwarte wyłączenia")
        self._przycisk_przemieszczenie = QPushButton("Przemieszczenie towaru (UE)")
        self._przycisk_call_off = QPushButton("Magazyn call-off (wysyłka)")
        self._przycisk_call_off_zdarzenie = QPushButton("Magazyn call-off (przejęcie, powrót, ustanie)")
        self._przycisk_call_off_lista = QPushButton("Otwarte wysyłki call-off")
        self._przycisk_call_off_zdarzenia_lista = QPushButton("Zdarzenia call-off (numery)")
        # Zapłata spoza wyciągu za zakup na metodzie kasowej nabywcy (art. 86 ust. 10e ustawy o VAT).
        self._przycisk_zaplata_kasowa = QPushButton("Zapłata kasowa…")
        self._przycisk_zaplata_kasowa.setEnabled(False)
        self._przycisk_zaplata_kasowa.setToolTip(
            "Zapisuje zapłatę spoza wyciągu za zaznaczony zakup, gdy nabywca rozlicza go na metodzie kasowej. "
            "Odliczenie VAT idzie w okresie zapłaty. Zapłata z dopasowanego wyciągu liczy się sama."
        )
        # Zbiorcza korekta zakupu (art. 86 ust. 19a ustawy o VAT): podział jej kwoty między faktury pierwotne.
        self._przycisk_podzial_korekty = QPushButton("Podział korekty…")
        self._przycisk_podzial_korekty.setEnabled(False)
        self._przycisk_podzial_korekty.setToolTip(
            "Wpisuje, jaka część kwoty zbiorczej korekty przypada na każdą fakturę pierwotną (metoda kasowa). "
            "Dla faktury, która nie jest zbiorczą korektą, program odmawia."
        )
        self._przycisk_rr_rolnik = QPushButton("Rolnik VAT RR")
        self._przycisk_rr_zmien_rolnika = QPushButton("Zmień rolnika VAT RR")
        self._przycisk_rr_wystaw = QPushButton("Wystaw fakturę VAT RR")
        self._przycisk_rr_zaplac = QPushButton("Zapłać fakturę VAT RR")
        self._przycisk_rr_korekta = QPushButton("Korekta faktury VAT RR")
        self._przycisk_rr_cofnij_zaplate = QPushButton("Cofnij zapłatę VAT RR")
        self._przycisk_rr_rozlicz_korekte = QPushButton("Rozlicz korektę VAT RR")
        # Import usług księguje się do KPiR (`uslugi.zakupy_zagraniczne`);
        # tor ksiąg handlowych nie ma jeszcze dekretu importu usług.
        self._przycisk_zagraniczny.setVisible(not self._ksiegi_handlowe)
        self._przycisk_pomin = QPushButton(_ETYKIETA_POMIN)
        self._przycisk_pomin.setEnabled(False)
        # Reprezentacja (art. 23 ust. 1 pkt 23 PIT): oznaczenie wolno tylko przed zaksięgowaniem.
        self._przycisk_reprezentacja = QPushButton("Oznacz reprezentację")
        self._przycisk_reprezentacja.setToolTip(
            "Wydatek na reprezentację nie jest kosztem uzyskania przychodów. Przed zaksięgowaniem."
        )
        self._przycisk_reprezentacja.setEnabled(False)
        self._przycisk_cofnij_reprezentacje = QPushButton("Cofnij reprezentację")
        self._przycisk_cofnij_reprezentacje.setEnabled(False)
        # Reprezentacja to koszt PIT (KPiR). `oznacz_zakup_jako_reprezentacje` odmawia dla ksiąg handlowych
        # (`wymagaj_ksiege_podatkowej`), więc na spółce przyciski nie są ofertą.
        self._przycisk_reprezentacja.setVisible(not self._ksiegi_handlowe)
        self._przycisk_cofnij_reprezentacje.setVisible(not self._ksiegi_handlowe)
        self._przycisk_xml = QPushButton("Otwórz XML")
        self._przycisk_xml.setEnabled(False)
        self._przycisk_odswiez = QPushButton("Odśwież")

        # Pasek przycisków w jednym wierszu rozpychał okno. `RzadZawijany` przenosi przyciski do następnej linii,
        # gdy nie mieszczą się w szerokości ekranu.
        pasek = RzadZawijany()
        pasek.addWidget(self._przycisk_pobierz)
        pasek.addWidget(self._przycisk_zaksieguj)
        pasek.addWidget(self._przycisk_zadekretuj)
        pasek.addWidget(self._przycisk_kurs)
        pasek.addWidget(self._przycisk_kurs_oryginalu)
        pasek.addWidget(self._przycisk_zagraniczny)
        pasek.addWidget(self._przycisk_odliczenie_importu)
        pasek.addWidget(self._przycisk_adres_dostawcy)
        pasek.addWidget(self._przycisk_wewnetrzny)
        pasek.addWidget(self._przycisk_anuluj_wewnetrzny)
        pasek.addWidget(self._przycisk_anuluj_przemieszczenie)
        pasek.addWidget(self._przycisk_dowod_przemieszczenia)
        pasek.addWidget(self._przycisk_stawka_przemieszczenia)
        pasek.addWidget(self._przycisk_anuluj_call_off)
        pasek.addWidget(self._przycisk_wycofaj_dostawe_art17)
        pasek.addWidget(self._przycisk_wycofaj_import_uslug)
        pasek.addWidget(self._przycisk_anuluj_zdarzenie_call_off)
        pasek.addWidget(self._przycisk_powrot_wylaczenia)
        pasek.addWidget(self._przycisk_ustanie_wylaczenia)
        pasek.addWidget(self._przycisk_otwarte_wylaczenia)
        pasek.addWidget(self._przycisk_przemieszczenie)
        pasek.addWidget(self._przycisk_call_off)
        pasek.addWidget(self._przycisk_call_off_zdarzenie)
        pasek.addWidget(self._przycisk_call_off_lista)
        pasek.addWidget(self._przycisk_call_off_zdarzenia_lista)
        pasek.addWidget(self._przycisk_zaplata_kasowa)
        pasek.addWidget(self._przycisk_podzial_korekty)
        pasek.addWidget(self._przycisk_rr_rolnik)
        pasek.addWidget(self._przycisk_rr_zmien_rolnika)
        pasek.addWidget(self._przycisk_rr_wystaw)
        pasek.addWidget(self._przycisk_rr_zaplac)
        pasek.addWidget(self._przycisk_rr_korekta)
        pasek.addWidget(self._przycisk_rr_cofnij_zaplate)
        pasek.addWidget(self._przycisk_rr_rozlicz_korekte)
        pasek.addWidget(self._przycisk_pomin)
        pasek.addWidget(self._przycisk_reprezentacja)
        pasek.addWidget(self._przycisk_cofnij_reprezentacje)
        pasek.addWidget(self._przycisk_xml)
        pasek.addStretch()
        pasek.addWidget(self._przycisk_odswiez)

        # Stan 6: KSeF niedostępny — ilustracja `usluga-niedostepna` +
        # plakietka bursztynowa (`STAN_WYMAGA_UWAGI`) zamiast okna błędu,
        # patrz `_ustaw_siec_niedostepna`/`_wyczysc_siec_niedostepna`.
        # Ukryta na starcie i przez cały czas, gdy połączenie działa; gdy
        # widoczna, tabela NIE znika pod nią — w stanie 6 dane lokalne
        # zostają widoczne, więc ten `PustyStan` stoi
        # NAD tabelą jako pasek, nie zamiast niej.
        #
        # na PUSTEJ bazie oba `PustyStan` (ten i `_pusty_stan`
        # niżej) chciały się pokazać NARAZ — dwie pełne ilustracje jedna
        # pod drugą przepychały okno do 868 px, a długie zdanie wciśnięte
        # w rolę `naglowek` (duży, pogrubiony styl nagłówka, nie akapitu)
        # kolidowało z przyciskiem pod spodem. Naprawa idzie DWIEMA
        # drogami naraz: `_odswiez_widocznosc_stanow` pokazuje wyłącznie
        # JEDEN blok na raz (stan 6 wygrywa z stanem 3 — patrz metoda), a
        # `_ustaw_siec_niedostepna` przenosi długie zdanie z `naglowek` do
        # `opis` (mniejsza czcionka, więcej miejsca na zawinięcie).
        self._pusty_stan_siec = PustyStan(STAN_WYMAGA_UWAGI, "usluga-niedostepna")
        self._pusty_stan_siec.setVisible(False)
        przycisk_ponow = QPushButton("Ponów próbę")
        przycisk_ponow.clicked.connect(self.odswiez)
        self._pusty_stan_siec.dodaj_przycisk(przycisk_ponow, glowny=True)

        # Stan 3 (pusta ewidencja) — ilustracja + plakietka + zdanie
        # prowadzące do akcji zamiast gołej pustej tabeli (`PustyStan`,
        # wzorzec `platnosci_miesiaca.py`). Ustawiane wyłącznie po
        # odebraniu wyniku `_POL_LISTA`, nigdy z domysłu — patrz
        # `_podmiot_zmieniony`. Chowany, gdy stan 6 jest aktywny (patrz
        # `_odswiez_widocznosc_stanow`) — dwa pełne `PustyStan` naraz są
        # dokładnie bramka opisana wyżej.
        self._pusty_stan = PustyStan(STAN_INFORMACJA, "pusty-dokumenty")
        przycisk_pusty_cta = QPushButton("Pobierz z KSeF")
        przycisk_pusty_cta.clicked.connect(self._pobierz_z_ksef)
        self._pusty_stan.dodaj_przycisk(przycisk_pusty_cta, glowny=True)

        # Ekran wyższy niż okno przewija się w pionie, dzięki temu okno zostaje 1180 x 820 px.
        uklad = uklad_przewijany(self)
        uklad.addWidget(self._naglowek)
        uklad.addLayout(pasek)
        uklad.addWidget(self._pusty_stan_siec)
        uklad.addWidget(self._pusty_stan)
        uklad.addWidget(self._tabela)
        self._panel_regul = self._buduj_panel_regul()
        # Reguły i propozycje są treścią toru KPiR (kolumna KPiR, odliczenie
        # VAT) — spółka z księgami handlowymi ich nie widzi, jak przycisku
        # „Zaksięguj do KPIR".
        self._panel_regul.setVisible(not self._ksiegi_handlowe)
        uklad.addWidget(self._panel_regul)
        self._panel_rr = self._buduj_panel_rr()
        # Faktury VAT RR to ewidencja toru KPiR (art. 116 ustawy o VAT); spółka jej nie prowadzi.
        self._panel_rr.setVisible(not self._ksiegi_handlowe)
        uklad.addWidget(self._panel_rr)
        self._odswiez_widocznosc_stanow()

        # Rodzic jest `self` (żyje tak długo, jak ekran) — patrz pułapka
        # opisana przy `NakladkaZajetosci` w `powloka.py`.
        self._zaslona = NakladkaZajetosci(self)

        self._przycisk_pobierz.clicked.connect(self._pobierz_z_ksef)
        self._przycisk_zaksieguj.clicked.connect(self._zaksieguj)
        self._przycisk_zadekretuj.clicked.connect(self._zadekretuj)
        self._przycisk_kurs.clicked.connect(self._uzupelnij_kurs)
        self._przycisk_kurs_oryginalu.clicked.connect(self._uzupelnij_kurs_oryginalu)
        self._przycisk_zagraniczny.clicked.connect(self._dodaj_zagraniczny)
        self._przycisk_odliczenie_importu.clicked.connect(self._ustaw_odliczenie_importu)
        self._przycisk_adres_dostawcy.clicked.connect(self._uzupelnij_adres_dostawcy)
        self._przycisk_wewnetrzny.clicked.connect(self._dodaj_wewnetrzny)
        self._przycisk_anuluj_wewnetrzny.clicked.connect(self._anuluj_wewnetrzny)
        self._przycisk_anuluj_przemieszczenie.clicked.connect(self._anuluj_przemieszczenie)
        self._przycisk_dowod_przemieszczenia.clicked.connect(self._dowod_przemieszczenia)
        self._przycisk_stawka_przemieszczenia.clicked.connect(self._stawka_przemieszczenia)
        self._przycisk_anuluj_call_off.clicked.connect(self._anuluj_call_off)
        self._przycisk_wycofaj_dostawe_art17.clicked.connect(self._wycofaj_dostawe_art17)
        self._przycisk_wycofaj_import_uslug.clicked.connect(self._wycofaj_import_uslug)
        self._przycisk_anuluj_zdarzenie_call_off.clicked.connect(self._anuluj_zdarzenie_call_off)
        self._przycisk_powrot_wylaczenia.clicked.connect(self._powrot_wylaczenia)
        self._przycisk_ustanie_wylaczenia.clicked.connect(self._ustanie_wylaczenia)
        self._przycisk_otwarte_wylaczenia.clicked.connect(self._otwarte_wylaczenia)
        self._przycisk_przemieszczenie.clicked.connect(self._dodaj_przemieszczenie)
        self._przycisk_call_off.clicked.connect(self._dodaj_call_off)
        self._przycisk_call_off_zdarzenie.clicked.connect(self._zdarzenie_call_off)
        self._przycisk_call_off_lista.clicked.connect(self._lista_call_off)
        self._przycisk_call_off_zdarzenia_lista.clicked.connect(self._lista_zdarzen_call_off)
        self._przycisk_zaplata_kasowa.clicked.connect(self._zaplata_kasowa)
        self._przycisk_podzial_korekty.clicked.connect(self._podziel_korekte)
        self._przycisk_rr_rolnik.clicked.connect(self._dodaj_rolnika_rr)
        self._przycisk_rr_zmien_rolnika.clicked.connect(self._zmien_rolnika_rr)
        self._przycisk_rr_wystaw.clicked.connect(self._wystaw_rr)
        self._przycisk_rr_zaplac.clicked.connect(self._zaplac_rr)
        self._przycisk_rr_korekta.clicked.connect(self._korekta_rr)
        self._przycisk_rr_cofnij_zaplate.clicked.connect(self._cofnij_zaplate_rr)
        self._przycisk_rr_rozlicz_korekte.clicked.connect(self._rozlicz_korekte_rr)
        self._przycisk_pomin.clicked.connect(self._przelacz_pominiecie)
        self._przycisk_reprezentacja.clicked.connect(lambda: self._zmien_reprezentacje(True))
        self._przycisk_cofnij_reprezentacje.clicked.connect(lambda: self._zmien_reprezentacje(False))
        self._przycisk_xml.clicked.connect(self._otworz_xml)
        self._przycisk_odswiez.clicked.connect(self.odswiez)
        self._tabela.selectionModel().selectionChanged.connect(
            self._ustaw_stan_przyciskow
        )

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for id_polecenia in (_POL_LISTA, _POL_REGULY, _POL_PROPOZYCJE_REGUL, _POL_RR_LISTA, _POL_RR_ROLNICY):
            router.zarejestruj(id_polecenia, self._blad)
        # Każde polecenie, które zajmuje ekran, ma właściciela: inaczej odmowa trafia do `OknoGlowne`
        # i zasłona zostaje do restartu.
        for id_polecenia in _POLECENIA_ZAJMUJACE:
            router.zarejestruj(id_polecenia, self._blad)
        # Identyfikatory zbiorcze nie zajmują ekranu, ale ich wyjątek ma wrócić tutaj, a nie do `OknoGlowne`.
        router.zarejestruj(_POL_ZBIORCZE, self._blad)

    def _buduj_panel_rr(self) -> QWidget:
        """Faktury VAT RR z ewidencji: tabela i wydruk PDF zaznaczonej faktury.
        Listę czyta ta sama usługa co CLI `rr lista` i strona; PDF to `rr pdf`."""
        tytul = QLabel("Faktury VAT RR")
        self._tabela_rr = QTableWidget(0, len(_KOLUMNY_RR))
        self._tabela_rr.setHorizontalHeaderLabels(_KOLUMNY_RR)
        self._tabela_rr.setMinimumHeight(200)
        self._tabela_rr.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._tabela_rr.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela_rr.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        zastosuj_wyglad_tabeli(self._tabela_rr)
        naglowek_rr = self._tabela_rr.horizontalHeader()
        naglowek_rr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self._tabela_rr.selectionModel().selectionChanged.connect(self._ustaw_stan_przyciskow)

        self._przycisk_rr_pdf = QPushButton("Otwórz PDF faktury RR")
        self._przycisk_rr_pdf.setEnabled(False)
        self._przycisk_rr_pdf.clicked.connect(self._otworz_pdf_rr)
        pasek_rr = QHBoxLayout()
        pasek_rr.addWidget(self._przycisk_rr_pdf)
        pasek_rr.addStretch()

        panel = QWidget()
        uklad_panelu = QVBoxLayout(panel)
        uklad_panelu.setContentsMargins(0, 0, 0, 0)
        uklad_panelu.addWidget(tytul)
        uklad_panelu.addWidget(self._tabela_rr)
        uklad_panelu.addLayout(pasek_rr)
        return panel

    def _tytul_propozycji_regul(self) -> str:
        """Nagłówek propozycji. Spółka nie ma tego panelu, więc progu nie czyta. Błędny próg w configu nie
        zatrzymuje budowy okna: treść odmowy idzie w nagłówek, a lista propozycji zostaje pusta, bez zgłaszania błędu."""
        if self._ksiegi_handlowe:
            return "Propozycje reguł"
        try:
            prog = self._cfg.prog_reguly_zakupu
        except KonfiguracjaError as e:
            return zdanie_wylaczenia_propozycji(str(e))
        return tytul_propozycji_regul(prog)

    def _buduj_panel_regul(self) -> QWidget:
        """Panel reguł księgowania zakupu (migracja 0061): tabela reguł
        z usuwaniem i ręcznym dodaniem, tabela propozycji (pojawiają się,
        gdy config ma `[kpir] prog_reguly_zakupu`) z zapisem i odrzuceniem.
        Reguła PODPOWIEDZA przy księgowaniu i nigdy nie księguje sama."""
        tytul = QLabel("Reguły księgowania zakupu")

        self._tabela_regul = QTableWidget(0, len(_KOLUMNY_REGUL))
        self._tabela_regul.setHorizontalHeaderLabels(_KOLUMNY_REGUL)
        self._tabela_regul.setMinimumHeight(200)
        self._tabela_regul.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        zastosuj_wyglad_tabeli(self._tabela_regul)
        naglowek_tabeli = self._tabela_regul.horizontalHeader()
        naglowek_tabeli.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_tabeli.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self._tabela_regul.selectionModel().selectionChanged.connect(
            self._ustaw_stan_przyciskow
        )

        self._przycisk_regula_dodaj = QPushButton("Nowa reguła…")
        self._przycisk_regula_usun = QPushButton("Usuń")
        self._przycisk_regula_usun.setEnabled(False)
        pasek_regul = QHBoxLayout()
        pasek_regul.addWidget(self._przycisk_regula_dodaj)
        pasek_regul.addWidget(self._przycisk_regula_usun)
        pasek_regul.addStretch()

        tytul_propozycji = QLabel(self._tytul_propozycji_regul())
        tytul_propozycji.setWordWrap(True)
        self._tabela_propozycji = QTableWidget(0, len(_KOLUMNY_PROPOZYCJI_REGUL))
        self._tabela_propozycji.setHorizontalHeaderLabels(_KOLUMNY_PROPOZYCJI_REGUL)
        self._tabela_propozycji.setMinimumHeight(200)
        self._tabela_propozycji.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        zastosuj_wyglad_tabeli(self._tabela_propozycji)
        naglowek_propozycji = self._tabela_propozycji.horizontalHeader()
        naglowek_propozycji.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        naglowek_propozycji.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_propozycji.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        naglowek_propozycji.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self._tabela_propozycji.selectionModel().selectionChanged.connect(
            self._ustaw_stan_przyciskow
        )

        self._przycisk_propozycja_zapisz = QPushButton("Zapisz regułę")
        self._przycisk_propozycja_zapisz.setEnabled(False)
        self._przycisk_propozycja_odrzuc = QPushButton("Odrzuć")
        self._przycisk_propozycja_odrzuc.setEnabled(False)
        pasek_propozycji = QHBoxLayout()
        pasek_propozycji.addWidget(self._przycisk_propozycja_zapisz)
        pasek_propozycji.addWidget(self._przycisk_propozycja_odrzuc)
        pasek_propozycji.addStretch()

        self._przycisk_regula_dodaj.clicked.connect(self._dodaj_regule)
        self._przycisk_regula_usun.clicked.connect(self._usun_regule)
        self._przycisk_propozycja_zapisz.clicked.connect(self._zapisz_propozycje)
        self._przycisk_propozycja_odrzuc.clicked.connect(self._odrzuc_propozycje)

        panel = QWidget()
        uklad_panelu = QVBoxLayout(panel)
        uklad_panelu.setContentsMargins(0, 0, 0, 0)
        uklad_panelu.addWidget(tytul)
        uklad_panelu.addWidget(self._tabela_regul)
        uklad_panelu.addLayout(pasek_regul)
        uklad_panelu.addWidget(tytul_propozycji)
        uklad_panelu.addWidget(self._tabela_propozycji)
        uklad_panelu.addLayout(pasek_propozycji)
        wyjasnienie = QLabel(
            "Reguła PODPOWIEDZA te wartości w oknie księgowania (i w CLI, i na "
            "stronie) i nigdy nie księguje sama — wpis powstaje wyłącznie z "
            "Twojej decyzji. Propozycje pojawiają się dopiero, gdy config.toml "
            "ma klucz [kpir] prog_reguly_zakupu."
        )
        wyjasnienie.setWordWrap(True)
        uklad_panelu.addWidget(wyjasnienie)
        return panel

    def _zaznaczony_rr(self) -> WierszRR | None:
        indeksy = self._tabela_rr.selectionModel().selectedRows()
        if not indeksy or indeksy[0].row() >= len(self._wiersze_rr):
            return None
        return self._wiersze_rr[indeksy[0].row()]

    def _pokaz_rr(self, wiersze: tuple[WierszRR, ...]) -> None:
        self._wiersze_rr = tuple(wiersze)
        self._tabela_rr.setRowCount(len(self._wiersze_rr))
        for wiersz, faktura in enumerate(self._wiersze_rr):
            korekta = faktura.rodzaj == "korekta"
            # Numer wiersza to numer dokumentu; korektę opisuje kolumna "korekta faktury ..." (jak na stronie).
            kolumny = (
                faktura.numer,
                faktura.data_wystawienia,
                faktura.rolnik_nazwa,
                faktura.wartosc_netto,
                faktura.kwota_zwrotu,
                faktura.wartosc_brutto,
                f"korekta faktury {faktura.numer_korygowanej}" if korekta else (faktura.data_zaplaty or "nieopłacona"),
            )
            for kolumna, tekst in enumerate(kolumny):
                self._tabela_rr.setItem(wiersz, kolumna, QTableWidgetItem(tekst))
        self._ustaw_stan_przyciskow()

    def _otworz_pdf_rr(self) -> None:
        """Wydruk zaznaczonej faktury RR przez `polecenia.pdf_faktury_rr` (ta sama usługa co `rr pdf`)."""
        faktura = self._zaznaczony_rr()
        if faktura is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_RR_PDF,
            polecenia.pdf_faktury_rr,
            faktura_rr_id=faktura.id,
            opis=f"Wydruk faktury VAT RR {faktura.numer}.",
        )

    def _otworz_plik_rr(self, sciezka: str) -> None:
        # Serwer zapisuje wydruk pod stałą nazwą przy każdym wydruku, więc kopia z katalogu podręcznego
        # mogłaby być sprzed zapłaty. Okno zdalne zawsze pobiera plik od nowa.
        if self._pobieracz is not None:
            self._pobieracz.otworz(sciezka, nazwa_rodzaju="PDF")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(sciezka)):
            QMessageBox.warning(self, "Nie udało się otworzyć PDF", f"Ścieżka: {sciezka}")

    def _zaznaczona_regula(self) -> RegulaZakupu | None:
        indeksy = self._tabela_regul.selectionModel().selectedRows()
        if not indeksy or indeksy[0].row() >= len(self._reguly):
            return None
        return self._reguly[indeksy[0].row()]

    def _zaznaczona_propozycja(self) -> PropozycjaReguly | None:
        indeksy = self._tabela_propozycji.selectionModel().selectedRows()
        if not indeksy or indeksy[0].row() >= len(self._propozycje_regul):
            return None
        return self._propozycje_regul[indeksy[0].row()]

    def _wypelnij_tabele_regul(self) -> None:
        tabela = self._tabela_regul
        tabela.setRowCount(0)
        for regula in self._reguly:
            wiersz = tabela.rowCount()
            tabela.insertRow(wiersz)
            tabela.setItem(wiersz, 0, QTableWidgetItem(regula.sprzedawca_nip))
            tabela.setItem(
                wiersz,
                1,
                QTableWidgetItem(
                    opis_decyzji(
                        regula.kolumna_kosztu,
                        regula.prawo_do_odliczenia,
                        regula.proporcja,
                        regula.srodek_trwaly,
                        regula.podstawa_czesciowego,
                    )
                ),
            )
        self._ustaw_stan_przyciskow()

    def _wypelnij_tabele_propozycji(self) -> None:
        tabela = self._tabela_propozycji
        tabela.setRowCount(0)
        for p in self._propozycje_regul:
            wiersz = tabela.rowCount()
            tabela.insertRow(wiersz)
            tabela.setItem(wiersz, 0, QTableWidgetItem(p.sprzedawca_nazwa or ""))
            tabela.setItem(wiersz, 1, QTableWidgetItem(p.sprzedawca_nip))
            tabela.setItem(
                wiersz,
                2,
                QTableWidgetItem(
                    opis_decyzji(
                        p.kolumna_kosztu,
                        p.prawo_do_odliczenia,
                        p.proporcja,
                        p.srodek_trwaly,
                        p.podstawa_czesciowego,
                    )
                ),
            )
            tabela.setItem(wiersz, 3, QTableWidgetItem(str(p.liczba_decyzji)))
        self._ustaw_stan_przyciskow()

    def _dodaj_regule(self) -> None:
        dialog = RegulaZakupuDialog(self)
        if dialog.exec() != RegulaZakupuDialog.DialogCode.Accepted:
            return
        try:
            proporcja = dialog.proporcja()
        except NieprawidloweDaneError as e:
            QMessageBox.warning(self, "Nieprawidłowa proporcja", str(e))
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_REGULA_DODAJ,
            polecenia.dodaj_regule_zakupu,
            opis=f"Zapis reguły księgowania zakupu dla NIP {dialog.sprzedawca_nip()}",
            sprzedawca_nip=dialog.sprzedawca_nip(),
            kolumna_kosztu=dialog.kolumna_kosztu(),
            prawo_do_odliczenia=dialog.odliczenie(),
            proporcja=proporcja,
            podstawa_czesciowego=dialog.podstawa_czesciowego(),
            srodek_trwaly=dialog.srodek_trwaly(),
        )

    def _usun_regule(self) -> None:
        regula = self._zaznaczona_regula()
        if regula is None:
            return
        odpowiedz = QMessageBox.question(
            self,
            "Usunąć regułę?",
            f"Usunąć regułę dla NIP {regula.sprzedawca_nip}?\n"
            "Księgowanie tego sprzedawcy wraca bez podpowiedzi.",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_REGULA_USUN,
            polecenia.usun_regule_zakupu,
            regula.regula_id,
            opis=f"Usunięcie reguły księgowania zakupu dla NIP {regula.sprzedawca_nip}",
        )

    def _zapisz_propozycje(self) -> None:
        p = self._zaznaczona_propozycja()
        if p is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_REGULA_DODAJ,
            polecenia.dodaj_regule_zakupu,
            opis=f"Zapis reguły księgowania zakupu z propozycji dla NIP {p.sprzedawca_nip}",
            sprzedawca_nip=p.sprzedawca_nip,
            kolumna_kosztu=p.kolumna_kosztu,
            prawo_do_odliczenia=p.prawo_do_odliczenia,
            proporcja=p.proporcja,
            podstawa_czesciowego=p.podstawa_czesciowego,
            srodek_trwaly=p.srodek_trwaly,
        )

    def _odrzuc_propozycje(self) -> None:
        p = self._zaznaczona_propozycja()
        if p is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PROPOZYCJA_ODRZUC,
            polecenia.odrzuc_propozycje_reguly,
            p.sprzedawca_nip,
            opis=f"Odrzucenie propozycji reguły dla NIP {p.sprzedawca_nip}",
        )

    def odswiez(self) -> None:
        rok = self._stan.rok_podatkowy
        self._naglowek.setText(f"Faktury zakupu — rok {rok}")
        # "Odśwież" jest jedynym gestem "spróbuj ponownie" wskazanym w
        # komunikacie stanu 6 (`_ustaw_siec_niedostepna`) — kliknięcie
        # zdejmuje blokadę PRZED nowym odczytem, żeby przycisk PULL wrócił
        # do stanu klikalnego i kolejna próba mogła w ogóle wystartować.
        # Sam odczyt listy jest lokalny (baza), więc nie dowodzi powrotu
        # łączności — dowodzi go dopiero następny udany PULL.
        self._wyczysc_siec_niedostepna()
        self._kontekst.wyslij(
            self._watek, _POL_LISTA, polecenia.pobierz_faktury_zakupu, rok
        )
        if not self._ksiegi_handlowe:
            # Reguły i propozycje to odczyty toru KPiR; spółka ich nie ma,
            # więc nie zleca się nawet odczytu (na pustej tabeli spółka
            # zobaczyłaby błędne „brak reguł" zamiast braku panelu).
            self._kontekst.wyslij(self._watek, _POL_RR_LISTA, polecenia.lista_faktur_rr, rok=rok)
            self._kontekst.wyslij(self._watek, _POL_RR_ROLNICY, polecenia.lista_rolnikow_rr)
            self._kontekst.wyslij(self._watek, _POL_REGULY, polecenia.pobierz_reguly_zakupu)
            self._kontekst.wyslij(
                self._watek, _POL_PROPOZYCJE_REGUL, polecenia.pobierz_propozycje_regul_zakupu
            )

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        """Przełączenie podmiotu czyści listę NATYCHMIAST. Odświeżenie
        zleca `OknoGlowne`, ale odpowiedź przyjdzie dopiero za chwilę —
        przez tę chwilę pod nazwą nowego podmiotu leżałyby faktury
        poprzedniego.

        Stan 3 i 6 chowane tu WPROST, nie tylko nadpisywane przy kolejnym
        wyniku: `_pusty_stan` ustawiany przez `_pokaz_pusto_lub_nie`
        twierdzi "ewidencja pusta" o danych, które jeszcze nie wróciły
        dla NOWEGO podmiotu — zostawienie starego zdania byłoby fałszywym
        potwierdzeniem pustki. Stan łączności też jest per-podmiot tylko
        pozornie (to ten sam KSeF), ale nie ma powodu ciągnąć transparentu
        poprzedniego podmiotu na nowy."""
        self._model.ustaw_wiersze(())
        self._pokaz_rr(())
        self._lista_pusta = False
        self._wyczysc_siec_niedostepna()
        # `_wyczysc_siec_niedostepna` powyżej odświeża widoczność TYLKO
        # gdy `_siec_niedostepna` było prawdą (wychodzi wcześnie w
        # przeciwnym razie) — wywołanie tu jest BEZWARUNKOWE, żeby
        # `_lista_pusta = False` zdjęte linijkę wyżej zawsze dotarło do
        # widżetów, niezależnie od stanu tamtej flagi.
        self._odswiez_widocznosc_stanow()
        # Bezwarunkowo, na końcu: `_ustaw_zajety(False)` jest jedyną
        # drogą do `_ustaw_stan_przyciskow`, więc to TU każdy przycisk
        # ekranu zostaje PRZELICZONY z pustego zaznaczenia zamiast zostać
        # zapamiętanym z poprzedniego podmiotu (klasa błędu „martwe
        # przyciski") — dotyczy to także `Nie księguję`.
        #
        #: zlecenie w
        # locie z ZWYKŁEGO powodu (PULL albo zaksięgowanie, nie awaria
        # sieci) zostawiało `_przycisk_pobierz`/`_przycisk_odswiez`
        # wyłączone NA ZAWSZE: zaległa odpowiedź ginie w `przyjmij` w
        # `_wynik_gotowy`, nic już ich nie odblokuje.
        self._ustaw_zajety(False)

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        # Zapadka na zaległe odpowiedzi — pierwsza instrukcja metody,
        # przed jakimkolwiek wpisem na ekran (patrz `kontekst_powloki.py`).
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_LISTA:
            self._model.ustaw_wiersze(wynik)  # type: ignore[arg-type]
            self._pokaz_pusto_lub_nie(wynik)
        elif id_polecenia == _POL_PULL:
            self._ustaw_zajety(False)
            # Wynik wrócił — KSeF odpowiedziało, więc ewentualna blokada
            # stanu 6 z poprzedniej próby przestała być prawdą.
            self._wyczysc_siec_niedostepna()
            dialog = RaportPullDialog(wynik, parent=self)  # type: ignore[arg-type]
            dialog.exec()
            self.odswiez()
            # Identyfikatory zbiorcze zlecamy po raporcie i po odświeżeniu listy: wątek ma jedną kolejkę,
            # a odczyt listy nie może czekać za zapytaniami o identyfikatory. Nie blokują przycisków i nie zmieniają listy.
            self._kontekst.wyslij(
                self._watek,
                _POL_ZBIORCZE,
                polecenia.wykonaj_ksef_zbiorcze,
                opis="Sprawdzenie identyfikatorów zbiorczych po pobraniu",
                srodowisko=self._stan.ksef_srodowisko,
            )
        elif id_polecenia == _POL_ZBIORCZE:
            bledy = wynik.bledy  # type: ignore[attr-defined]
            if bledy:
                QMessageBox.warning(
                    self,
                    "Identyfikatory zbiorcze",
                    "\n".join(f"OSTRZEŻENIE (identyfikatory zbiorcze): {blad}" for blad in bledy),
                )
        elif id_polecenia == _POL_ZAKSIEGUJ:
            self._ustaw_zajety(False)
            self._pokaz_wynik_zaksiegowania(wynik)
            self.odswiez()
        elif id_polecenia == _POL_KURS:
            self._ustaw_zajety(False)
            self._pokaz_wynik_kursu(wynik)
            self.odswiez()
        elif id_polecenia == _POL_KURS_ORYGINALU:
            self._ustaw_zajety(False)
            self._pokaz_wynik_kursu_oryginalu(wynik)
            self.odswiez()
        elif id_polecenia == _POL_PODPOWIEDZ_REGULY:
            self._ustaw_zajety(False)
            wiersz, self._wiersz_do_zaksiegowania = self._wiersz_do_zaksiegowania, None
            if wiersz is not None:
                self._otworz_zaksieguj(wiersz, wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_REGULY:
            self._reguly = tuple(wynik)  # type: ignore[arg-type]
            self._wypelnij_tabele_regul()
        elif id_polecenia == _POL_PROPOZYCJE_REGUL:
            self._propozycje_regul = tuple(wynik)  # type: ignore[arg-type]
            self._wypelnij_tabele_propozycji()
        elif id_polecenia == _POL_REGULA_DODAJ:
            self._ustaw_zajety(False)
            QMessageBox.information(
                self,
                "Reguła zapisana",
                f"Zapisano regułę księgowania id={wynik} — podpowie przy "
                "kolejnych księgowaniach tego sprzedawcy (nie księguje sama).",
            )
            self.odswiez()
        elif id_polecenia == _POL_REGULA_USUN:
            self._ustaw_zajety(False)
            QMessageBox.information(self, "Reguła usunięta", "Reguła księgowania usunięta.")
            self.odswiez()
        elif id_polecenia == _POL_PROPOZYCJA_ODRZUC:
            self._ustaw_zajety(False)
            QMessageBox.information(
                self,
                "Propozycja odrzucona",
                "Propozycja odrzucona — nie wróci, dopóki decyzje księgowania "
                "wyglądają tak samo.",
            )
            self.odswiez()
        elif id_polecenia == _POL_ZADEKRETUJ:
            self._ustaw_zajety(False)
            self._pokaz_wynik_zadekretowania(wynik)
            self.odswiez()
        elif id_polecenia == _POL_ZAGRANICZNY:
            self._ustaw_zajety(False)
            self._pokaz_wynik_zagraniczny(wynik)
            self.odswiez()
        elif id_polecenia == _POL_ODLICZENIE_IMPORTU:
            self._ustaw_zajety(False)
            # Zdanie o złożonym JPK (wynik usługi) trzeba pokazać, bo sama zmiana nie dociera do pliku.
            if isinstance(wynik, str) and wynik.strip():
                QMessageBox.information(self, "Prawo do odliczenia importu", wynik.strip())
            self.odswiez()
        elif id_polecenia == _POL_ADRES_DOSTAWCY:
            self._ustaw_zajety(False)
            self.odswiez()
        elif id_polecenia == _POL_ZAPLATA_KASOWA:
            self._ustaw_zajety(False)
            QMessageBox.information(
                self,
                "Zapłata na metodzie kasowej",
                "Zapisano zapłatę spoza wyciągu. Dowód: wpis w dzienniku zdarzeń.",
            )
            # Lista musi pokazać stan po zapisie, a nie sprzed niego.
            self.odswiez()
        elif id_polecenia == _POL_RR_LISTA:
            self._pokaz_rr(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_RR_ROLNICY:
            self._rolnicy = tuple(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_RR_ROLNIK:
            self._ustaw_zajety(False)
            QMessageBox.information(
                self,
                "Rolnik zapisany",
                f"Zapisano rolnika ryczałtowego id={wynik}. Wybierz go z listy przy wystawieniu faktury VAT RR.",
            )
            self.odswiez()
        elif id_polecenia == _POL_RR_ZMIEN_ROLNIKA:
            self._ustaw_zajety(False)
            QMessageBox.information(
                self,
                "Rolnik zmieniony",
                "Zmieniono adres, rachunek albo wskazanie w KSeF rolnika. Faktury już wystawione zostają bez zmian.",
            )
            self.odswiez()
        elif id_polecenia == _POL_RR_WYSTAW:
            self._ustaw_zajety(False)
            assert isinstance(wynik, WynikRR)
            QMessageBox.information(
                self,
                "Faktura VAT RR wystawiona",
                f"Wystawiono fakturę VAT RR {wynik.numer} (id {wynik.id}). Koszt netto wpisany do KPiR w miesiącu wystawienia; zwrot VAT rozstrzyga zapłata.",
            )
            self.odswiez()
        elif id_polecenia == _POL_RR_ZAPLAC:
            self._ustaw_zajety(False)
            assert isinstance(wynik, WynikZaplatyRR)
            # Prawo do odliczenia i zwrot w KPiR zmieniają skutek zapłaty, więc okno podaje je wprost.
            prawo = (
                f"Prawo do odliczenia: tak, w okresie {wynik.okres_vat}."
                if wynik.ma_prawo_odliczenia
                else "Prawo do odliczenia: nie."
            )
            zwrot = (
                f"Zwrot {wynik.zwrot_w_kpir} zł wpisany do KPiR w miesiącu wystawienia."
                if wynik.zwrot_w_kpir is not None
                else "Bez wpisu zwrotu w KPiR."
            )
            QMessageBox.information(
                self,
                "Faktura VAT RR zapłacona",
                f"Zapłacono fakturę VAT RR {wynik.numer}.\n{prawo}\nPowód: {wynik.powod}.\n{zwrot}",
            )
            self.odswiez()
        elif id_polecenia == _POL_RR_KOREKTA:
            self._ustaw_zajety(False)
            assert isinstance(wynik, WynikKorektyRR)
            linie = [
                f"Wystawiono fakturę VAT RR KOREKTA {wynik.numer} do faktury pierwotnej.",
                f"Netto {wynik.netto_przed} zł → {wynik.netto_po} zł, zwrot {wynik.zwrot_przed} zł → {wynik.zwrot_po} zł.",
                f"KPiR: wpis {wynik.kpir_wpis_id} w miesiącu {wynik.kpir_miesiac}.",
            ]
            if wynik.do_rozliczenia:
                linie.append(
                    "Faktura zapłacona z odliczeniem: różnica zwrotu czeka na rozliczenie "
                    "przyciskiem „Rozlicz korektę VAT RR”."
                )
            QMessageBox.information(self, "Faktura VAT RR KOREKTA", "\n".join(linie))
            self.odswiez()
        elif id_polecenia == _POL_RR_COFNIJ_ZAPLATE:
            self._ustaw_zajety(False)
            assert isinstance(wynik, WynikCofnieciaZaplatyRR)
            QMessageBox.information(self, "Zapłata cofnięta", f"Cofnięto zapłatę faktury VAT RR {wynik.numer}.")
            self.odswiez()
        elif id_polecenia == _POL_RR_ROZLICZ_KOREKTE:
            self._ustaw_zajety(False)
            assert isinstance(wynik, WynikRozliczeniaKorektyRR)
            komunikat = f"Rozliczono korektę VAT RR {wynik.numer}: {wynik.powod}."
            if wynik.korekta_jpk is not None:
                komunikat += f" {wynik.korekta_jpk}"
            QMessageBox.information(self, "Korekta rozliczona", komunikat)
            self.odswiez()
        elif id_polecenia == _POL_RR_PDF:
            self._ustaw_zajety(False)
            self._otworz_plik_rr(str(wynik))
        elif id_polecenia == _POL_WEWNETRZNY:
            self._ustaw_zajety(False)
            self._pokaz_wynik_wewnetrzny(wynik)
        elif id_polecenia == _POL_ANULUJ_WEWNETRZNY:
            self._ustaw_zajety(False)
            QMessageBox.information(self, "Anulowano", str(wynik))
        elif id_polecenia in (_POL_DOWOD_PRZEMIESZCZENIA, _POL_STAWKA_PRZEMIESZCZENIA):
            self._ustaw_zajety(False)
            tytul = "Dowód wywozu" if id_polecenia == _POL_DOWOD_PRZEMIESZCZENIA else "Stawka krajowa"
            QMessageBox.information(self, tytul, str(wynik))
        elif id_polecenia in (_POL_ANULUJ_PRZEMIESZCZENIE, _POL_ANULUJ_CALL_OFF, _POL_ANULUJ_ZDARZENIE_CALL_OFF):
            self._ustaw_zajety(False)
            QMessageBox.information(self, "Anulowanie", str(wynik))
        elif id_polecenia in (_POL_WYCOFAJ_DOSTAWE_ART17, _POL_WYCOFAJ_IMPORT_USLUG):
            self._ustaw_zajety(False)
            QMessageBox.information(self, _tytul_wycofania(id_polecenia), str(wynik))
            # Lista musi pokazać wiersz po wycofaniu, a nie stan sprzed niego.
            self.odswiez()
        elif id_polecenia in (_POL_ZAMKNIJ_WYLACZENIE, _POL_USTANIE_WYLACZENIA, _POL_OTWARTE_WYLACZENIA):
            self._ustaw_zajety(False)
            QMessageBox.information(self, "Wyłączenia z art. 13 ust. 4", str(wynik))
        elif id_polecenia == _POL_PRZEMIESZCZENIE:
            self._ustaw_zajety(False)
            self._pokaz_wynik_przemieszczenia(wynik)
        elif id_polecenia == _POL_CALL_OFF:
            self._ustaw_zajety(False)
            assert isinstance(wynik, tuple)
            id_wysylki, uwaga_wysylki = wynik
            tekst = f"Zapisano wysyłkę call-off id={id_wysylki}."
            QMessageBox.information(
                self, "Magazyn call-off", tekst if uwaga_wysylki is None else f"{tekst} {uwaga_wysylki}"
            )
        elif id_polecenia == _POL_CALL_OFF_ZDARZENIE:
            self._ustaw_zajety(False)
            # Przejęcie zwraca numer zdarzenia (do anulowania), powrót (numer zdarzenia, uwaga), ustanie i rozliczenie
            # (id, numer WEW, uwaga). Zdanie o korekcie dopisuje się tylko wtedy, gdy nie jest None.
            uwaga: str | None = None
            if isinstance(wynik, int):
                tekst = f"Zapisano zdarzenie wysyłki call-off, numer zdarzenia {wynik} (do anulowania)."
            else:
                assert isinstance(wynik, tuple)
                if len(wynik) == 2:
                    tekst = f"Zapisano zdarzenie wysyłki call-off, numer zdarzenia {wynik[0]} (do anulowania)."
                    uwaga = wynik[1]
                else:
                    tekst = f"Zapisano zdarzenie wysyłki call-off. Dokument: {wynik[1]}."
                    uwaga = wynik[2]
            QMessageBox.information(self, "Magazyn call-off", tekst if uwaga is None else f"{tekst} {uwaga}")
        elif id_polecenia == _POL_CALL_OFF_LISTA:
            self._ustaw_zajety(False)
            QMessageBox.information(self, "Otwarte wysyłki call-off", self._opis_otwartych(wynik))
        elif id_polecenia == _POL_CALL_OFF_ZDARZENIA_LISTA:
            self._ustaw_zajety(False)
            QMessageBox.information(self, "Zdarzenia call-off", self._opis_zdarzen_call_off(wynik))
        elif id_polecenia == _POL_REPREZENTACJA:
            self._ustaw_zajety(False)
            self.odswiez()
        elif id_polecenia == _POL_POMIN:
            self._ustaw_zajety(False)
            # `odswiez` przeładowuje listę z bazy — dopiero wtedy
            # `wiersz.pominieta` i `status_opis` mówią prawdę, a przycisk
            # dostaje nową etykietę przez `_ustaw_stan_przyciskow`.
            # Bez tego ekran pokazywałby stan sprzed decyzji.
            self.odswiez()

    def _pokaz_pusto_lub_nie(self, wiersze) -> None:
        self._lista_pusta = not wiersze
        if self._lista_pusta:
            rok = self._stan.rok_podatkowy
            self._pusty_stan.ustaw(
                STAN_INFORMACJA,
                "pusty-dokumenty",
                "Pierwsze uruchomienie",
                f"Brak faktur zakupu w roku {rok}.",
                "Pobierz je z KSeF przyciskiem „Pobierz z KSeF” w pasku "
                "narzędzi powyżej albo przyciskiem obok ilustracji.",
            )
        self._odswiez_widocznosc_stanow()

    def _odswiez_widocznosc_stanow(self) -> None:
        """Jeden blok widoczny naraz, nigdy dwa: stan 6
        (`_siec_niedostepna`) WYGRYWA z stanem 3 (`_lista_pusta`) — gdy
        KSeF nie odpowiada, właściciel ma zobaczyć TO, nie powtórzone
        „pierwsze uruchomienie" obok. Tabela wraca na widok za każdym
        razem, gdy `_pusty_stan` (stan 3) schodzi — także wtedy, gdy
        schodzi z POWODU stanu 6, żeby ewentualne dane lokalne (stan 6:
        „dane lokalne pozostają widoczne") miały gdzie
        się pokazać."""
        stan3_widoczny = self._lista_pusta and not self._siec_niedostepna
        self._pusty_stan_siec.setVisible(self._siec_niedostepna)
        self._pusty_stan.setVisible(stan3_widoczny)
        self._tabela.setVisible(not stan3_widoczny)

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        #: `_wynik_gotowy` wyżej ma tę zapadkę, `_blad` jej nie
        # miała — błąd zaległego zlecenia (z podmiotu, który właściciel
        # już opuścił) wpisywałby stan 6 (KSeF niedostępny) albo pokazał
        # okno komunikatu opisujące podmiot, który nie jest już na
        # ekranie.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_PODPOWIEDZ_REGULY:
            self._wiersz_do_zaksiegowania = None
        if id_polecenia in _POLECENIA_ZAJMUJACE:
            self._ustaw_zajety(False)
        if (
            id_polecenia in (_POL_WYCOFAJ_DOSTAWE_ART17, _POL_WYCOFAJ_IMPORT_USLUG)
            and isinstance(wyjatek, NieprawidloweDaneError)
            and wyjatek.kod == "rejestr_vat.dostawa_art17_inny_rok"
            and self._wycofanie_czeka is not None
        ):
            # Storno w innym roku: program pyta właściciela i ponawia to samo wycofanie z jego potwierdzeniem.
            czekajace, self._wycofanie_czeka = self._wycofanie_czeka, None
            odpowiedz = QMessageBox.question(
                self,
                _tytul_wycofania(id_polecenia),
                f"{wyjatek}\n\nWycofać mimo to?",
            )
            if odpowiedz == QMessageBox.StandardButton.Yes:
                self._wyslij_wycofanie(*czekajace, potwierdzam_inny_rok=True)
            return
        if id_polecenia == _POL_PULL and isinstance(wyjatek, httpx.TransportError):
            # Stan 6, nie stan 5: `httpx.TransportError` (i jego podklasy —
            # `ConnectError`, `TimeoutException`, ...) znaczy "połączenie się
            # nie odbyło", inaczej niż `KsefError` (kod `ksef.pull`)/`HTTPStatusError`,
            # gdzie KSeF ODPOWIEDZIAŁO (choćby odmownie) — to zostaje
            # zwykłym błędem domenowym niżej. Świadomie ŻADNEGO okna
            # `pokaz_blad_domenowy` tutaj: w stanie 6 dane lokalne zostają
            # widoczne, a wyszarza się wyłącznie to, co
            # wymaga sieci — modalne okno błędu przesłoniłoby tabelę, którą
            # właściciel akurat ma prawo dalej czytać.
            self._ustaw_siec_niedostepna(
                "KSeF nie odpowiada — dane lokalne pozostają widoczne. "
                "Pobieranie nowych faktur jest wyłączone, dopóki połączenie nie "
                "wróci. Kliknij „Odśwież”, aby spróbować ponownie."
            )
            return
        pokaz_blad_domenowy(self, wyjatek)
        if isinstance(wyjatek, BazaError) and wyjatek.kod == "eksport.po_zapisie":
            # Zapis jest już w bazie, a odmówił tylko eksport po nim. Lista ma pokazać stan po zapisie, bo inaczej
            # ponowne wystawienie dałoby drugi numer tej samej faktury.
            self.odswiez()

    def _ustaw_siec_niedostepna(self, powod: str) -> None:
        self._siec_niedostepna = True
        # Nagłówek KRÓTKI (styl `pusty-stan-naglowek` jest duży i
        # pogrubiony — myślany na kilka słów, nie na trzy zdania), pełne
        # `powod` idzie do `opis` (mniejsza czcionka akapitu). Zadanie
        #: `powod` wciśnięty wprost w `naglowek` zawijał się na trzy
        # linie i kolidował z przyciskiem pod spodem.
        self._pusty_stan_siec.ustaw(
            STAN_WYMAGA_UWAGI,
            "usluga-niedostepna",
            "Usługa chwilowo niedostępna",
            "KSeF nie odpowiada",
            powod,
        )
        self._przycisk_pobierz.setToolTip(powod)
        self._odswiez_widocznosc_stanow()
        self._ustaw_zajety(False)

    def _wyczysc_siec_niedostepna(self) -> None:
        if not self._siec_niedostepna:
            return
        self._siec_niedostepna = False
        self._przycisk_pobierz.setToolTip("")
        self._odswiez_widocznosc_stanow()
        self._ustaw_zajety(False)

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._zajety = zajety
        self._ustaw_stan_przyciskow()
        if zajety:
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._zaslona.ukryj()

    def _zaznaczony_wiersz(self):
        indeksy = self._tabela.selectionModel().selectedRows()
        if not indeksy:
            return None
        return self._model.wiersz(indeksy[0].row())

    def _ustaw_stan_przyciskow(self, *_argumenty) -> None:
        """JEDNO miejsce liczące stan KAŻDEGO przycisku tego ekranu.

        Wcześniej stan `Zaksięguj` powstawał w DWÓCH miejscach naraz
        (`_ustaw_zajety` i `_selekcja_zmieniona`), obu warunkowo i po
        różnych regułach: pierwsze włączało przycisk dla dowolnego
        zaznaczonego wiersza, drugie tylko dla `mozna_zaksiegowac`. Który
        wygrywał, zależało od kolejności zdarzeń. To jest klasa błędu
        „martwe przyciski" z 
        martwe-przyciski.md`, w którym ten ekran jest jednym z czterech
        potwierdzonych.

        Metoda jest WYLICZAJĄCA, nie zapamiętująca: czyta bieżące
        zaznaczenie i bieżące flagi za każdym razem. Dlatego wolno ją
        wołać BEZWARUNKOWO — i tak robi `_podmiot_zmieniony`, po
        wyczyszczeniu listy, żeby po przełączeniu podmiotu żaden przycisk
        nie został włączony pamięcią po poprzednim.

        `*_argumenty` pochłania parę `(selected, deselected)` z sygnału
        `selectionChanged`; ta metoda niczego z niej nie potrzebuje, bo
        pyta model o zaznaczenie sama."""
        wiersz = self._zaznaczony_wiersz()
        wolny = not self._zajety
        self._przycisk_pobierz.setEnabled(wolny and not self._siec_niedostepna)
        self._przycisk_zagraniczny.setEnabled(wolny)
        # Prawo do odliczenia dopisuje się tylko do faktury spoza KSeF (sprzed migracji 0216 go nie ma).
        self._przycisk_odliczenie_importu.setEnabled(
            wolny and wiersz is not None and wiersz.zrodlo == "poza_ksef"
        )
        # Adres K_5B wymaga JPK_PKPiR; bez niego program odmawia wiersza, więc okno pozwala go uzupełnić.
        # Gdy adres już jest, przycisk nie działa: usługa nie nadpisuje adresu z dokumentu.
        self._przycisk_adres_dostawcy.setEnabled(
            wolny and wiersz is not None and wiersz.adres_dostawcy_brak
        )
        self._przycisk_wewnetrzny.setEnabled(wolny)
        self._przycisk_anuluj_wewnetrzny.setEnabled(wolny)
        self._przycisk_anuluj_przemieszczenie.setEnabled(wolny)
        self._przycisk_dowod_przemieszczenia.setEnabled(wolny)
        self._przycisk_stawka_przemieszczenia.setEnabled(wolny)
        self._przycisk_anuluj_call_off.setEnabled(wolny)
        self._przycisk_wycofaj_dostawe_art17.setEnabled(wolny)
        self._przycisk_wycofaj_import_uslug.setEnabled(wolny)
        self._przycisk_anuluj_zdarzenie_call_off.setEnabled(wolny)
        self._przycisk_powrot_wylaczenia.setEnabled(wolny)
        self._przycisk_ustanie_wylaczenia.setEnabled(wolny)
        self._przycisk_otwarte_wylaczenia.setEnabled(wolny)
        self._przycisk_przemieszczenie.setEnabled(wolny)
        self._przycisk_call_off.setEnabled(wolny)
        self._przycisk_call_off_zdarzenie.setEnabled(wolny)
        self._przycisk_call_off_lista.setEnabled(wolny)
        self._przycisk_call_off_zdarzenia_lista.setEnabled(wolny)
        self._przycisk_zaplata_kasowa.setEnabled(wolny and wiersz is not None)
        self._przycisk_podzial_korekty.setEnabled(wolny and wiersz is not None)
        self._przycisk_odswiez.setEnabled(wolny)
        # Faktura spoza KSeF nie ma pliku XML.
        self._przycisk_xml.setEnabled(
            wolny and wiersz is not None and wiersz.zrodlo != "poza_ksef"
        )
        self._przycisk_zaksieguj.setEnabled(
            wolny and wiersz is not None and wiersz.mozna_zaksiegowac
        )
        self._przycisk_zadekretuj.setEnabled(
            wolny and wiersz is not None and wiersz.mozna_zaksiegowac
        )
        # Kurs potrzebny w walucie obcej, gdy brakuje kursu PIT albo kursu VAT z innego dnia (ta sama
        # reguła co usługa). Zapisany kurs wolno poprawić ręcznie, dopóki zakup nie wszedł do rozliczeń.
        poprawa = wiersz is not None and wiersz.kurs_do_poprawy and not wiersz.potrzebuje_kursu
        self._przycisk_kurs.setText("Popraw" if poprawa else "Uzupełnij kurs")
        self._przycisk_kurs.setEnabled(
            wolny and wiersz is not None and (wiersz.potrzebuje_kursu or wiersz.kurs_do_poprawy)
        )
        # Kurs faktury pierwotnej dotyczy tylko korekty KOR albo KOR_ROZ w walucie obcej. Czy oryginał jest w programie,
        # rozstrzyga usługa i odmawia z powodem, więc przycisk nie zgaduje.
        self._przycisk_kurs_oryginalu.setEnabled(
            wolny
            and wiersz is not None
            and wiersz.waluta != "PLN"
            and wiersz.rodzaj_faktury in ("KOR", "KOR_ROZ")
        )
        # Pominąć wolno tylko fakturę NIEZAKSIĘGOWANĄ (zaksięgowana jest
        # elementem KPiR — wypisanie jej stamtąd to storno, osobna
        # decyzja). Cofnąć wolno zawsze, gdy pominięcie istnieje. Ta sama
        # reguła co w `uslugi.ksef`, która i tak odmówi; tu jest po to,
        # żeby właściciel zobaczył wyszarzenie zamiast okna błędu.
        self._przycisk_pomin.setText(
            _ETYKIETA_COFNIJ if wiersz is not None and wiersz.pominieta else _ETYKIETA_POMIN
        )
        self._przycisk_pomin.setEnabled(
            wolny
            and wiersz is not None
            and (wiersz.pominieta or wiersz.mozna_pominac)
        )
        niezaksiegowana = wiersz is not None and not wiersz.pominieta and wiersz.status_ksiegowania == "niezaksiegowana"
        self._przycisk_reprezentacja.setEnabled(wolny and niezaksiegowana)
        self._przycisk_cofnij_reprezentacje.setEnabled(wolny and niezaksiegowana)
        self._przycisk_regula_usun.setEnabled(wolny and self._zaznaczona_regula() is not None)
        faktura_rr = self._zaznaczony_rr()
        self._przycisk_rr_pdf.setEnabled(wolny and faktura_rr is not None)
        # Korekta nie ma zapłaty ani korekty: przyciski zapłaty, korekty i cofnięcia idą tylko z faktury pierwotnej.
        rr_pierwotna = faktura_rr if faktura_rr is not None and faktura_rr.rodzaj == "faktura" else None
        self._przycisk_rr_zaplac.setEnabled(wolny and rr_pierwotna is not None and rr_pierwotna.data_zaplaty is None)
        self._przycisk_rr_korekta.setEnabled(wolny and rr_pierwotna is not None)
        self._przycisk_rr_cofnij_zaplate.setEnabled(
            wolny and rr_pierwotna is not None and rr_pierwotna.data_zaplaty is not None
        )
        self._przycisk_rr_rozlicz_korekte.setEnabled(
            wolny and faktura_rr is not None and faktura_rr.do_rozliczenia
        )
        propozycja_wybrana = self._zaznaczona_propozycja() is not None
        self._przycisk_propozycja_zapisz.setEnabled(wolny and propozycja_wybrana)
        self._przycisk_propozycja_odrzuc.setEnabled(wolny and propozycja_wybrana)
        self._przycisk_pomin.setEnabled(
            wolny
            and wiersz is not None
            and (wiersz.pominieta or wiersz.mozna_pominac)
        )

    def _otworz_xml(self) -> None:
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None:
            return
        if self._pobieracz is not None:
            self._pobieracz.otworz(wiersz.sciezka_xml, nazwa_rodzaju="XML")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(wiersz.sciezka_xml)):
            QMessageBox.warning(
                self, "Nie udało się otworzyć XML", f"Ścieżka: {wiersz.sciezka_xml}"
            )

    def _pobierz_z_ksef(self) -> None:
        dialog = PobierzZKSeFDialog(self._stan.ksef_srodowisko, parent=self)
        if dialog.exec() != PobierzZKSeFDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PULL,
            polecenia.wykonaj_ksef_pull,
            opis="Pobranie faktur zakupu z KSeF",
            srodowisko=self._stan.ksef_srodowisko,
            od_daty=dialog.od_daty(),
        )

    def _uzupelnij_kurs(self) -> None:
        """Kurs faktury w walucie bez kursu NBP. Okno woła tę samą funkcję co CLI
        `kurs uzupelnij` i stronę (`polecenia.uzupelnij_kurs_zakupu`); odmowy (kurs już
        jest, faktura w PLN, brak kursu z NBP) wpadają w `_blad`."""
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None or not (wiersz.potrzebuje_kursu or wiersz.kurs_do_poprawy):
            return
        dialog = UzupelnijKursZakupuDialog(wiersz, parent=self)
        if dialog.exec() != UzupelnijKursZakupuDialog.DialogCode.Accepted:
            return
        z_nbp = dialog.z_nbp()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_KURS,
            polecenia.uzupelnij_kurs_zakupu,
            wiersz.id,
            opis=f"Uzupełnienie kursu faktury zakupu (id {wiersz.id})",
            kurs=None if z_nbp else dialog.kurs() or None,
            tabela=None if z_nbp else dialog.tabela() or None,
            kurs_vat=None if z_nbp else dialog.kurs_vat() or None,
            tabela_vat=None if z_nbp else dialog.tabela_vat() or None,
            z_nbp=z_nbp,
        )

    def _uzupelnij_kurs_oryginalu(self) -> None:
        """Kurs faktury pierwotnej dla korekty: dialog zbiera pięć pól bez wartości domyślnych, potem ta sama usługa
        co CLI `kurs oryginal-korekty`. Odmowa usługi wraca przez `_blad`, który zdejmuje zajętość ekranu."""
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None or not self._przycisk_kurs_oryginalu.isEnabled():
            return
        dialog = ZapiszKursOryginaluKorektyDialog(wiersz, parent=self)
        if dialog.exec() != ZapiszKursOryginaluKorektyDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_KURS_ORYGINALU,
            polecenia.zapisz_kurs_oryginalu_korekty,
            wiersz.id,
            opis=f"Zapis kursu faktury pierwotnej korekty (id {wiersz.id})",
            kurs_pit=dialog.kurs_pit(),
            tabela_pit=dialog.tabela_pit(),
            kurs_vat=dialog.kurs_vat(),
            tabela_vat=dialog.tabela_vat(),
            data_kursu=dialog.data_kursu(),
        )

    def _pokaz_wynik_kursu_oryginalu(self, wynik) -> None:
        """Wynik tej samej usługi co CLI: zapisane pięć wartości z tabelami i dniem publikacji, a przy zastąpieniu zdanie
        o poprzednim wpisie z tej samej funkcji adaptera."""
        wpis = wynik.wpis
        tekst = (
            f"Zapisano kurs faktury pierwotnej korekty: PIT {wpis.kurs_pit} ({wpis.tabela_pit}), "
            f"VAT {wpis.kurs_vat} ({wpis.tabela_vat}), dzień {wpis.data_kursu}."
        )
        zastapienie = wynik.zdanie_o_zastapieniu
        if zastapienie is not None:
            tekst = f"{tekst} {zastapienie}"
        QMessageBox.information(self, "Kurs faktury pierwotnej zapisany", tekst)

    def _pokaz_wynik_kursu(self, wynik) -> None:
        """Wynik tej samej usługi co CLI: kurs PIT z źródła `zrodlo` (`zapisany` gdy był już w fakturze) i kurs VAT,
        gdy go zapisano. Kurs VAT z NBP ma dzień publikacji, wpis ręczny nie."""
        if wynik.zrodlo == "nbp":
            zrodlo = f"z NBP, tabela {wynik.tabela} z dnia {wynik.data_publikacji.isoformat()}"
        elif wynik.zrodlo == "zapisany":
            zrodlo = f"zapisany wcześniej, tabela {wynik.tabela}"
        else:
            zrodlo = f"wpisany ręcznie, tabela {wynik.tabela}"
        linie = [
            f"{'Poprawiono' if wynik.poprawiono_pit else 'Uzupełniono'} kurs faktury {wynik.numer_faktury}: {wynik.kurs} ({zrodlo}).",
            f"Netto w złotych dla KPiR: {wynik.netto_pln} zł.",
        ]
        if wynik.kurs_vat is not None:
            if wynik.data_publikacji_vat is not None:
                zrodlo_vat = f"z NBP, tabela {wynik.tabela_vat} z dnia {wynik.data_publikacji_vat.isoformat()}"
            else:
                zrodlo_vat = f"wpisany ręcznie, tabela {wynik.tabela_vat}"
            nazwa_vat = "Poprawiono kurs" if wynik.poprawiono_vat else "Kurs"
            linie.append(f"{nazwa_vat} VAT (art. 31a ustawy o VAT): {wynik.kurs_vat} ({zrodlo_vat}).")
        QMessageBox.information(self, "Kurs uzupełniony", "\n".join(linie))

    def _zaksieguj(self) -> None:
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None or not wiersz.mozna_zaksiegowac:
            return
        # Podpowiedź reguły pyta usługa, nie lista z tego okna: usługa czyta NIP
        # znormalizowany, a porównanie surowych napisów gubiło reguły zapisane z
        # inną pisownią NIP. Dialog otwiera się po odpowiedzi wątku, w `_wynik_gotowy`.
        self._wiersz_do_zaksiegowania = wiersz
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PODPOWIEDZ_REGULY,
            polecenia.pobierz_podpowiedz_reguly_zakupu,
            wiersz.sprzedawca_nip,
            opis=f"Podpowiedź reguły księgowania zakupu (id {wiersz.id})",
        )

    def _otworz_zaksieguj(self, wiersz, regula: RegulaZakupu | None) -> None:
        """Dialog księgowania z podpowiedzią reguły: reguła WYPEŁNIA pola dialogu,
        decyzja zostaje przy użytkowniku."""
        dialog = ZaksiegujZakupDialog(wiersz, parent=self, regula=regula)
        if dialog.exec() != ZaksiegujZakupDialog.DialogCode.Accepted:
            return
        if not dialog.miesiac():
            QMessageBox.warning(self, "Brak danych", "Podaj miesiąc księgi (RRRR-MM).")
            return
        try:
            proporcja = dialog.proporcja()
        except NieprawidloweDaneError as e:
            QMessageBox.warning(self, "Nieprawidłowa proporcja", str(e))
            return
        try:
            leasing_wartosc, leasing_kategoria, leasing_czesc = dialog.leasing_samochodu()
        except NieprawidloweDaneError as e:
            QMessageBox.warning(self, "Nieprawidłowy limit leasingu", str(e))
            return
        try:
            samochod_rodzaj, samochod_wartosc = dialog.samochod_zakupu()
        except NieprawidloweDaneError as e:
            QMessageBox.warning(self, "Nieprawidłowy limit samochodu", str(e))
            return

        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAKSIEGUJ,
            polecenia.zaksieguj_fakture_zakupu,
            wiersz.id,
            opis=(
                f"Zaksięgowanie faktury zakupu (id {wiersz.id}) "
                f"w miesiącu {dialog.miesiac()}"
            ),
            miesiac=dialog.miesiac(),
            kolumna_kosztu=dialog.kolumna_kosztu(),
            odliczenie=dialog.odliczenie(),
            proporcja=proporcja,
            podstawa_czesciowego=dialog.podstawa_czesciowego(),
            srodek_trwaly=dialog.srodek_trwaly(),
            oryginal_spoza_programu=dialog.oryginal_spoza_programu(),
            leasing_wartosc_samochodu=leasing_wartosc,
            leasing_kategoria=leasing_kategoria,
            leasing_czesc_objeta_limitem=leasing_czesc,
            samochod_rodzaj=samochod_rodzaj,
            samochod_wartosc_ubezpieczenia=samochod_wartosc,
            przyczyna_korekty=dialog.przyczyna_korekty(),
        )

    def _ustaw_odliczenie_importu(self) -> None:
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None or wiersz.zrodlo != "poza_ksef":
            return
        dialog = OdliczenieImportuDialog(wiersz.numer_faktury, parent=self)
        if dialog.exec() != OdliczenieImportuDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ODLICZENIE_IMPORTU,
            partial(
                polecenia.ustaw_odliczenie_zakupu_zagranicznego,
                faktura_zakupu_id=wiersz.id,
                odliczenie=dialog.odliczenie(),
                rodzaj_zmiany=dialog.rodzaj_zmiany(),
                vat_zaksiegowany=dialog.vat_zaksiegowany(),
                proporcja_szacunkowa=dialog.proporcja_szacunkowa(),
                data_zaplaty=dialog.data_zaplaty(),
                koszt_poza_programem=dialog.koszt_poza_programem(),
            ),
            opis=f"Prawo do odliczenia importu, faktura {wiersz.numer_faktury}",
        )

    def _zmien_rolnika_rr(self) -> None:
        """Zmiana adresu, rachunku i wskazania KSeF rolnika przez `polecenia.zmien_rolnika_rr`. Ta sama usługa co CLI i strona."""
        from eliczydlo.gui.dialogi_vat_rr import ZmienRolnikaRRDialog

        dialog = ZmienRolnikaRRDialog(self._rolnicy, parent=self)
        if dialog.exec() != ZmienRolnikaRRDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_RR_ZMIEN_ROLNIKA,
            polecenia.zmien_rolnika_rr,
            opis="Zmiana danych rolnika ryczałtowego w fakturach VAT RR",
            **dialog.parametry(),
        )

    def _dodaj_rolnika_rr(self) -> None:
        """Rolnik ryczałtowy do faktur VAT RR przez `polecenia.dodaj_rolnika_rr`. Okno nie zna
        `cfg`, `conn` ani kontekstu: dostarcza je wątek i powłoka."""
        from eliczydlo.gui.dialogi_vat_rr import RolnikRRDialog

        dialog = RolnikRRDialog(parent=self)
        if dialog.exec() != RolnikRRDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_RR_ROLNIK,
            polecenia.dodaj_rolnika_rr,
            opis="Dodanie rolnika ryczałtowego do faktur VAT RR",
            **dialog.parametry(),
        )

    def _wystaw_rr(self) -> None:
        """Faktura VAT RR (art. 116 ustawy o VAT): wystawienie poza KSeF przez
        `polecenia.wystaw_fakture_rr`. Koszt netto księguje się już przy wystawieniu; zwrot VAT idzie z `_zaplac_rr`."""
        from eliczydlo.gui.dialogi_vat_rr import WystawRRDialog

        dialog = WystawRRDialog(self._rolnicy, parent=self)
        if dialog.exec() != WystawRRDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_RR_WYSTAW,
            polecenia.wystaw_fakture_rr,
            opis="Wystawienie faktury VAT RR",
            **dialog.parametry(),
        )

    def _zaplac_rr(self) -> None:
        """Zapłata zaznaczonej, nieopłaconej faktury VAT RR: dialog zbiera dzień, formę i rachunek, a tytuł
        przelewu podpowiada się z numeru i daty faktury. `polecenia.zaplac_fakture_rr` księguje zakup, KPiR
        i rejestr VAT w jednej operacji. Id faktury idzie z zaznaczenia, nie z pola do wpisania."""
        from eliczydlo.gui.dialogi_vat_rr import ZaplataRRDialog

        faktura = self._zaznaczony_rr()
        if faktura is None or faktura.data_zaplaty is not None:
            return
        dialog = ZaplataRRDialog(faktura, parent=self)
        if dialog.exec() != ZaplataRRDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_RR_ZAPLAC,
            polecenia.zaplac_fakture_rr,
            opis="Zapłata faktury VAT RR",
            **dialog.parametry(),
        )

    def _korekta_rr(self) -> None:
        """Faktura VAT RR KOREKTA do zaznaczonej faktury pierwotnej: dialog zbiera dzień, nową ilość i cenę oraz
        wybór oczywistej omyłki, a `polecenia.skoryguj_fakture_rr` liczy różnicę (ta sama usługa co CLI `rr korekta`)."""
        from eliczydlo.gui.dialogi_vat_rr import KorektaRRDialog

        faktura = self._zaznaczony_rr()
        if faktura is None or faktura.rodzaj != "faktura":
            return
        dialog = KorektaRRDialog(faktura, parent=self)
        if dialog.exec() != KorektaRRDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_RR_KOREKTA,
            polecenia.skoryguj_fakture_rr,
            opis="Korekta faktury VAT RR",
            **dialog.parametry(),
        )

    def _cofnij_zaplate_rr(self) -> None:
        """Cofnięcie zapłaty zaznaczonej, opłaconej faktury VAT RR po potwierdzeniu dialogiem. Usługa zdejmuje
        zapłatę, odliczenie i storno zwrotu w KPiR (ta sama usługa co CLI `rr cofnij-zaplate`)."""
        from eliczydlo.gui.dialogi_vat_rr import CofnijZaplateRRDialog

        faktura = self._zaznaczony_rr()
        if faktura is None or faktura.rodzaj != "faktura" or faktura.data_zaplaty is None:
            return
        dialog = CofnijZaplateRRDialog(faktura, parent=self)
        if dialog.exec() != CofnijZaplateRRDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_RR_COFNIJ_ZAPLATE,
            polecenia.cofnij_zaplate_rr,
            opis="Cofnięcie zapłaty faktury VAT RR",
            **dialog.parametry(),
        )

    def _rozlicz_korekte_rr(self) -> None:
        """Zwrot albo dopłata różnicy zryczałtowanego zwrotu z zaznaczonej korekty po zapłacie: dialog zbiera dzień,
        rachunek i tytuł albo dokument, a `polecenia.rozlicz_korekte_rr` zapisuje wiersz rejestru (ta sama usługa co CLI
        `rr rozlicz-korekte`)."""
        from eliczydlo.gui.dialogi_vat_rr import RozliczenieKorektyRRDialog

        faktura = self._zaznaczony_rr()
        if faktura is None or not faktura.do_rozliczenia:
            return
        dialog = RozliczenieKorektyRRDialog(faktura, parent=self)
        if dialog.exec() != RozliczenieKorektyRRDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_RR_ROZLICZ_KOREKTE,
            polecenia.rozlicz_korekte_rr,
            opis="Rozliczenie korekty VAT RR",
            **dialog.parametry(),
        )

    def _uzupelnij_adres_dostawcy(self) -> None:
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None or not wiersz.adres_dostawcy_brak:
            return
        dialog = AdresDostawcyDialog(wiersz.numer_faktury, parent=self)
        if dialog.exec() != AdresDostawcyDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ADRES_DOSTAWCY,
            partial(
                polecenia.uzupelnij_adres_dostawcy_zakupu,
                faktura_id=wiersz.id,
                adres=dialog.adres(),
            ),
            opis=f"Adres dostawcy faktury {wiersz.numer_faktury}",
        )

    def _dodaj_zagraniczny(self) -> None:
        dialog = ZakupZagranicznyDialog(self._cfg, self._watek, parent=self)
        if dialog.exec() != ZakupZagranicznyDialog.DialogCode.Accepted:
            return
        # Pusta data zapłaty bez „niezapłacona” odmawia w `accept()` dialogu, więc tu parametry są kompletne.
        parametry = dialog.parametry()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAGRANICZNY,
            # `opis` z formularza (opis faktury) zderzyłby się z `opis`
            # zlecenia (powód w kopercie kontekstu), więc parametry polecenia
            # idą związane, nie przez `**kwargs` zlecenia.
            partial(
                polecenia.dodaj_zakup_zagraniczny,
                kolumna_kosztu=dialog.kolumna_kosztu(),
                srodek_trwaly=dialog.srodek_trwaly(),
                **parametry,
            ),
            opis=f"Dodanie faktury zagranicznej {parametry['numer_faktury']}",
        )

    def _zadekretuj(self) -> None:
        """Tor ksiąg handlowych: sklejka faktury z dziennikiem
        (`polecenia.zadekretuj_fakture_zakupu` → `uslugi.ksiegi_dokumenty
        .zadekretuj_fakture_zakupu`). Dialog nie startuje z
        żadną z trzech odpowiedzi podatkowych wybraną automatycznie —
        przycisk „Zadekretuj" w dialogu jest wyłączony, dopóki wszystkie
        trzy nie mają jednoznacznej wartości."""
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None or not wiersz.mozna_zaksiegowac:
            return
        dialog = ZadekretujFaktureZakupuDialog(wiersz, parent=self)
        if dialog.exec() != ZadekretujFaktureZakupuDialog.DialogCode.Accepted:
            return
        try:
            proporcja = dialog.proporcja()
        except NieprawidloweDaneError as e:
            QMessageBox.warning(self, "Nieprawidłowa proporcja", str(e))
            return
        try:
            zaliczki = dialog.zaliczki()
        except NieprawidloweDaneError as e:
            QMessageBox.warning(self, "Nieprawidłowe zaliczki", str(e))
            return

        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZADEKRETUJ,
            polecenia.zadekretuj_fakture_zakupu,
            wiersz.id,
            opis=f"Zadekretowanie faktury zakupu (id {wiersz.id})",
            konto_kosztu=dialog.konto_kosztu(),
            termin=dialog.termin(),
            odliczenie=dialog.odliczenie(),
            proporcja=proporcja,
            podstawa_czesciowego=dialog.podstawa_czesciowego(),
            srodek_trwaly=dialog.srodek_trwaly(),
            konto_zaliczek=dialog.konto_zaliczek(),
            zaliczki=zaliczki,
            nie_rozlicza_zaliczek=dialog.nie_rozlicza_zaliczek(),
            w_biezacym_okresie=dialog.w_biezacym_okresie(),
        )

    def _zaplata_kasowa(self) -> None:
        """Zapłata spoza wyciągu za zaznaczony zakup na metodzie kasowej nabywcy: ta sama funkcja co
        `podatki vat-kasowy zaplata-zakup` (`polecenia.zaplac_zakup_kasowo`). Dialog nie ma wartości
        domyślnych, a anulowanie nie zapisuje niczego."""
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None:
            return
        dialog = ZaplataKasowaDialog(
            "Zapłata za zakup na metodzie kasowej",
            wiersz.numer_faktury,
            "Wpisz dzień zapłaty i kwotę brutto. Usługa sprawdzi, czy zakup ma wiersz kasowy w rejestrze "
            "zakupu i czy zapłaty nie przekraczają brutto.",
            parent=self,
        )
        if dialog.exec() != ZaplataKasowaDialog.DialogCode.Accepted:
            return
        dzien, kwota = dialog.zaplata()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAPLATA_KASOWA,
            polecenia.zaplac_zakup_kasowo,
            faktura_zakupu_id=wiersz.id,
            data_zaplaty=dzien,
            kwota=kwota,
            opis=f"Zapłata za zakup na metodzie kasowej {wiersz.numer_faktury}",
        )

    def _podziel_korekte(self) -> None:
        """Podział zbiorczej korekty zakupu między faktury pierwotne: ta sama funkcja co `podatki vat-kasowy podziel-korekte`
        i strona (`polecenia.podziel_korekte_zakupu_kasowo`). Części podaje się jako `ID=KWOTA;ID=KWOTA`; usługa sprawdza
        sumę, brutto faktur i to, czy wybrana faktura jest korektą. Anulowanie nie zapisuje niczego."""
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None:
            return
        tekst, ok = QInputDialog.getText(
            self,
            "Podział korekty zakupu",
            f"Korekta {wiersz.numer_faktury}: części jako ID=KWOTA;ID=KWOTA (id faktur pierwotnych, kwoty z groszami, "
            "razem równe kwocie korekty):",
        )
        if not ok:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PODZIAL_KORYGOWANIA,
            polecenia.podziel_korekte_zakupu_kasowo,
            korekta_id=wiersz.id,
            czesci=tekst,
            opis=f"Podział korekty zakupu {wiersz.numer_faktury}",
        )

    def _zmien_reprezentacje(self, reprezentacja: bool) -> None:
        """Oznaczenie albo cofnięcie reprezentacji. Okno woła tę samą funkcję co
        `kpir reprezentacja` i strona (reguła 4); odmowy (zaksięgowana faktura) wpadają w `_blad`."""
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_REPREZENTACJA,
            polecenia.oznacz_zakup_jako_reprezentacje,
            opis=f"Reprezentacja faktury zakupu (id {wiersz.id}): {'tak' if reprezentacja else 'nie'}",
            faktura_zakupu_id=wiersz.id,
            reprezentacja=reprezentacja,
        )

    def _przelacz_pominiecie(self) -> None:
        """Jeden przycisk, dwa kierunki — etykieta i akcja idą za
        `wiersz.pominieta`.

        Obie gałęzie wołają DOKŁADNIE te funkcje usługowe, które woła
        wiersz poleceń (`ksef pomin` / `ksef cofnij-pominiecie`) — okno
        nie liczy tu niczego samo (reguła 4). Odmowy (faktura
        zaksięgowana, miesiąc zamknięty) przychodzą stamtąd jako wyjątek
        i lądują w `_blad`; ekran ich nie powtarza własną logiką, żeby
        nie powstały dwie interpretacje jednej reguły."""
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None:
            return

        if wiersz.pominieta:
            self._ustaw_zajety(True)
            self._kontekst.wyslij(
                self._watek,
                _POL_POMIN,
                polecenia.cofnij_pominiecie_faktury_zakupu,
                wiersz.id,
                opis=f"Cofnięcie pominięcia faktury zakupu (id {wiersz.id})",
            )
            return

        dialog = PominFaktureZakupuDialog(wiersz, parent=self)
        if dialog.exec() != PominFaktureZakupuDialog.DialogCode.Accepted:
            return
        # Przycisk „Zapisz decyzję" jest wyłączony przy pustym powodzie,
        # więc tu nie ma jak trafić z pustym — sprawdzenie zostaje jako
        # zapadka na wypadek zmiany dialogu, bo usługa i tak odmówi, a
        # nieme zlecenie kosztowałoby okno błędu zamiast wyszarzenia.
        if not dialog.powod():
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_POMIN,
            polecenia.pomin_fakture_zakupu,
            wiersz.id,
            opis=f"Pominięcie faktury zakupu (id {wiersz.id})",
            powod=dialog.powod(),
        )

    def _pokaz_wynik_zaksiegowania(self, wynik) -> None:
        if wynik.wpis_id is None and wynik.rejestr_vat_id is None and wynik.opis_kosztu is None:
            QMessageBox.information(
                self,
                "Faktura odfiltrowana",
                "Sprzedawca testowy (api-test) — faktura NIE została zaksięgowana.",
            )
            return
        if wynik.wpis_id is None and wynik.rejestr_vat_id is None:
            tresc = "Zaksięgowano korektę bez wpisu KPiR i bez wiersza rejestru VAT."
        elif wynik.wpis_id is None:
            tresc = "Zaksięgowano korektę tylko w VAT, bez wpisu KPiR."
        else:
            tresc = f"Zaksięgowano jako kpir_wpis id={wynik.wpis_id}."
        if wynik.rejestr_vat_id is not None:
            tresc += f"\nZasilono rejestr VAT (zakup): id={wynik.rejestr_vat_id}."
        tresc += f"\n{wynik.opis_kosztu}"
        if wynik.informacja is not None:
            tresc += f"\n{wynik.informacja}"
        QMessageBox.information(self, "Zaksięgowano", tresc)
        self._zaproponuj_regule(wynik)

    def _zaproponuj_regule(self, wynik) -> None:
        """Propozycja reguły PO udanym księgowaniu (licznik jednakowych
        decyzji w `kpir.reguly`). Zapisanie i odrzucenie są decyzjami
        użytkownika; „Zostaw" niczego nie zapisuje — propozycja wróci na
        liście przy następnym odświeżeniu."""
        p = getattr(wynik, "propozycja_reguly", None)
        if p is None:
            return
        pytanie = QMessageBox(self)
        pytanie.setWindowTitle("Propozycja reguły księgowania zakupu")
        pytanie.setText(
            f"{jednakowe_decyzje(p.liczba_decyzji)} księgowania dla NIP "
            f"{p.sprzedawca_nip} ({opis_decyzji(p.kolumna_kosztu, p.prawo_do_odliczenia, p.proporcja, p.srodek_trwaly, p.podstawa_czesciowego)}).\n\n"
            "Zapisać regułę? Podpowie te wartości przy kolejnych fakturach "
            "tego sprzedawcy (i nigdy nie księguje sama)."
        )
        przycisk_zapisz = pytanie.addButton("Zapisz regułę", QMessageBox.ButtonRole.YesRole)
        przycisk_odrzuc = pytanie.addButton("Odrzuć propozycję", QMessageBox.ButtonRole.NoRole)
        pytanie.addButton("Zostaw propozycję", QMessageBox.ButtonRole.RejectRole)
        pytanie.exec()
        if pytanie.clickedButton() is przycisk_zapisz:
            self._ustaw_zajety(True)
            self._kontekst.wyslij(
                self._watek,
                _POL_REGULA_DODAJ,
                polecenia.dodaj_regule_zakupu,
                opis=f"Zapis reguły księgowania zakupu z propozycji dla NIP {p.sprzedawca_nip}",
                sprzedawca_nip=p.sprzedawca_nip,
                kolumna_kosztu=p.kolumna_kosztu,
                prawo_do_odliczenia=p.prawo_do_odliczenia,
                proporcja=p.proporcja,
                podstawa_czesciowego=p.podstawa_czesciowego,
                srodek_trwaly=p.srodek_trwaly,
            )
        elif pytanie.clickedButton() is przycisk_odrzuc:
            self._ustaw_zajety(True)
            self._kontekst.wyslij(
                self._watek,
                _POL_PROPOZYCJA_ODRZUC,
                polecenia.odrzuc_propozycje_reguly,
                p.sprzedawca_nip,
                opis=f"Odrzucenie propozycji reguły dla NIP {p.sprzedawca_nip}",
            )

    def _dodaj_wewnetrzny(self) -> None:
        dialog = DokumentWewnetrznyDialog(parent=self)
        if dialog.exec() != DokumentWewnetrznyDialog.DialogCode.Accepted:
            return
        parametry = dialog.parametry()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_WEWNETRZNY,
            partial(
                polecenia.zapisz_dokument_wewnetrzny,
                rodzaj=parametry["rodzaj"],
                data_zdarzenia=parametry["data_zdarzenia"],
                nazwa_odbiorcy=parametry["nazwa_odbiorcy"],
                wartosc=parametry["wartosc"],
                stawka=parametry["stawka"],
                ilosc=parametry["ilosc"],
                odliczenie=parametry["odliczenie"],
                ewidencja=parametry["ewidencja"],
            ),
            opis=f"Dokument wewnętrzny VAT ({parametry['rodzaj'] or 'bez rodzaju'})",
        )

    def _dodaj_przemieszczenie(self) -> None:
        dialog = PrzemieszczenieDialog(parent=self)
        if dialog.exec() != PrzemieszczenieDialog.DialogCode.Accepted:
            return
        parametry = dialog.parametry()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PRZEMIESZCZENIE,
            partial(
                polecenia.zapisz_przemieszczenie,
                rodzaj=parametry["rodzaj"],
                data=parametry["data"],
                kraj=parametry["kraj"],
                wartosc=parametry["wartosc"],
                nr_vat_ue=parametry["nr_vat_ue"],
                stawka=parametry["stawka"],
                odliczenie=parametry["odliczenie"],
                proporcja=parametry["proporcja"],
                punkt=parametry["punkt"],
                data_powrotu=parametry["data_powrotu"],
                opis=parametry["opis"],
                ilosc=parametry["ilosc"],
            ),
            opis=f"Przemieszczenie towaru ({parametry['rodzaj'] or 'bez rodzaju'})",
        )

    def _dodaj_call_off(self) -> None:
        dialog = CallOffDialog(parent=self)
        if dialog.exec() != CallOffDialog.DialogCode.Accepted:
            return
        parametry = dialog.parametry()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_CALL_OFF,
            partial(
                polecenia.zapisz_call_off,
                nazwa_nabywcy=parametry["nazwa_nabywcy"],
                nr_vat_nabywcy=parametry["nr_vat_nabywcy"],
                nr_vat_wlasny=parametry["nr_vat_wlasny"],
                data_wysylki=parametry["data_wysylki"],
                data_wprowadzenia=parametry["data_wprowadzenia"],
                wartosc=parametry["wartosc"],
                adres_magazynu=parametry["adres_magazynu"],
                opis=parametry["opis"],
                ilosc=parametry["ilosc"],
            ),
            opis="Magazyn call-off (wysyłka do magazynu)",
        )

    def _zdarzenie_call_off(self) -> None:
        dialog = CallOffZdarzenieDialog(parent=self)
        if dialog.exec() != CallOffZdarzenieDialog.DialogCode.Accepted:
            return
        p = dialog.parametry()
        if not p["id"].isdigit():
            QMessageBox.warning(self, "Zdarzenie wysyłki", "Podaj numer wysyłki (liczbę) z listy otwartych wysyłek.")
            return
        numer = int(p["id"])
        dzien = p["data"]
        # Zdarzenia zwracają różne typy (przejęcie nic, ustanie i rozliczenie krotkę), więc typ to wspólne polecenie.
        wykonanie: Polecenie
        if p["rodzaj"] == "przejecie":
            wykonanie = partial(
                polecenia.przejecie_call_off, call_off_id=numer, data=dzien, wartosc=p["wartosc"]
            )
        elif p["rodzaj"] == "powrot":
            wykonanie = partial(
                polecenia.powrot_call_off, call_off_id=numer, data=dzien, wartosc=p["wartosc"]
            )
        elif p["rodzaj"] == "ustanie":
            wykonanie = partial(
                polecenia.ustanie_call_off,
                call_off_id=numer,
                data=dzien,
                powod=p["powod"],
                wartosc=p["wartosc"],
                nr_vat_wlasny=p["nr_vat_wlasny"],
            )
        elif p["rodzaj"] == "rozlicz":
            wykonanie = partial(
                polecenia.rozlicz_call_off, call_off_id=numer, na_dzien=dzien, nr_vat_wlasny=p["nr_vat_wlasny"]
            )
        else:
            QMessageBox.warning(self, "Zdarzenie wysyłki", "Wybierz rodzaj zdarzenia.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_CALL_OFF_ZDARZENIE,
            wykonanie,
            opis=f"Zdarzenie wysyłki call-off ({p['rodzaj']})",
        )

    def _lista_zdarzen_call_off(self) -> None:
        """Przejęcia i powroty z numerami do anulowania, także z wysyłek zamkniętych: ta sama funkcja co CLI i strona."""
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_CALL_OFF_ZDARZENIA_LISTA,
            polecenia.zdarzenia_call_off,
            opis="Zdarzenia call-off",
        )

    @staticmethod
    def _opis_zdarzen_call_off(zdarzenia) -> str:
        if not zdarzenia:
            return "Brak przejęć i powrotów call-off."
        wiersze = [
            f"nr {z.id}: {z.rodzaj} z {z.data.isoformat()}, wysyłka nr {z.call_off_id}" for z in zdarzenia
        ]
        return "\n".join(wiersze) + "\n\nNumer zdarzenia podajesz przy anulowaniu przejęcia albo powrotu."

    def _lista_call_off(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_CALL_OFF_LISTA,
            polecenia.otwarte_call_off,
            opis="Otwarte wysyłki call-off",
        )

    @staticmethod
    def _opis_otwartych(wysylki) -> str:
        if not wysylki:
            return "Brak otwartych wysyłek call-off."
        wiersze: list[str] = []
        for w in wysylki:
            wiersze.append(
                f"id={w.id}, nabywca {w.nazwa_nabywcy} ({w.nr_vat_nabywcy}), pozostało {w.pozostalo} zł, "
                f"termin {w.termin.isoformat()}, WDT z art. 13 ust. 3 dnia {w.konwersja.isoformat()}"
            )
            # Numer zdarzenia podaje się do anulowania przejęcia albo powrotu.
            wiersze.extend(
                f"  zdarzenie {z.id}: {z.rodzaj} {z.data.isoformat()}, {z.wartosc} zł" for z in w.zdarzenia
            )
        return "\n".join(wiersze)

    def _pokaz_wynik_przemieszczenia(self, wynik) -> None:
        QMessageBox.information(self, "Przemieszczenie towaru", wynik.opis)

    def _pokaz_wynik_wewnetrzny(self, wynik) -> None:
        QMessageBox.information(self, "Dokument wewnętrzny", wynik.opis)

    def _anuluj_wewnetrzny(self) -> None:
        """Anulowanie dokumentu WEW po numerze: ta sama funkcja co CLI i strona. Anulowanie nie ma
        cofnięcia, więc pyta o numer, powód i potwierdzenie tak/nie przed wysłaniem."""
        numer, ok = QInputDialog.getText(
            self, "Anuluj dokument wewnętrzny", "Numer dokumentu (WEW/RRRR/NNNN):"
        )
        if not ok or not numer.strip():
            return
        powod, ok = QInputDialog.getText(
            self, "Anuluj dokument wewnętrzny", "Dlaczego dokument jest błędny:"
        )
        if not ok or not powod.strip():
            return
        odpowiedz = QMessageBox.question(
            self,
            "Anuluj dokument wewnętrzny",
            f"Anulować {numer.strip()}? Dokument zostaje z numerem, znika z JPK i z sumy prezentów. "
            "Cofnięcia nie ma.",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ANULUJ_WEWNETRZNY,
            potwierdzone_w_dialogu(
                self._watek,
                partial(
                    polecenia.anuluj_dokument_wewnetrzny,
                    dowod=numer.strip(),
                    powod=powod.strip(),
                ),
            ),
            opis=f"Anulowanie dokumentu wewnętrznego {numer.strip()}",
        )

    def _powrot_wylaczenia(self) -> None:
        tytul = "Powrót towaru z wyłączenia"
        dowod, ok = QInputDialog.getText(self, tytul, "Numer wyłączenia (WEW/RRRR/NNNN):")
        if not ok or not dowod.strip():
            return
        dzien, ok = QInputDialog.getText(self, tytul, "Dzień powrotu towaru do Polski (RRRR-MM-DD):")
        if not ok or not dzien.strip():
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAMKNIJ_WYLACZENIE,
            partial(polecenia.zamknij_wylaczenie, dowod=dowod.strip(), na_dzien=dzien.strip()),
            opis=f"{tytul} {dowod.strip()}",
        )

    def _ustanie_wylaczenia(self) -> None:
        tytul = "Ustanie wyłączenia (WDT)"
        dowod, ok = QInputDialog.getText(self, tytul, "Numer wyłączenia (WEW/RRRR/NNNN):")
        if not ok or not dowod.strip():
            return
        dzien, ok = QInputDialog.getText(self, tytul, "Dzień ustania warunków (RRRR-MM-DD), WDT powstaje tego dnia:")
        if not ok or not dzien.strip():
            return
        nr_vat_ue, ok = QInputDialog.getText(self, tytul, "Numer VAT UE podatnika w kraju wyłączenia:")
        if not ok or not nr_vat_ue.strip():
            return
        # WDT z ustania wyłączenia trafia do JPK_V7M i VAT-UE, a cofnięcia nie ma: pytamy przed zleceniem.
        odpowiedz = QMessageBox.question(
            self,
            tytul,
            f"Ustanie wyłączenia {dowod.strip()} tworzy WDT za {dzien.strip()} w JPK_V7M i VAT-UE "
            f"(nr {nr_vat_ue.strip()}). Cofnięcia nie ma. Zapisać?",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_USTANIE_WYLACZENIA,
            potwierdzone_w_dialogu(
                self._watek,
                partial(
                    polecenia.ustanie_wylaczenia,
                    dowod=dowod.strip(),
                    na_dzien=dzien.strip(),
                    nr_vat_ue=nr_vat_ue.strip(),
                ),
            ),
            opis=f"{tytul} {dowod.strip()}",
        )

    def _otwarte_wylaczenia(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_OTWARTE_WYLACZENIA,
            polecenia.otwarte_wylaczenia,
            opis="Otwarte wyłączenia",
        )

    def _anuluj_wpis(
        self,
        *,
        tytul: str,
        pytanie_numeru: str,
        konwertuj: type[str] | type[int],
        id_polecenia: str,
        funkcja,
        argument: str,
        opis: str,
    ) -> None:
        """Wspólne pytanie o numer, powód i potwierdzenie przed anulowaniem przemieszczenia albo call-off. Ta sama funkcja
        co CLI i strona. Anulowanie nie ma cofnięcia, więc pyta tak/nie przed wysłaniem."""
        numer, ok = QInputDialog.getText(self, tytul, pytanie_numeru)
        if not ok or not numer.strip():
            return
        try:
            wartosc = konwertuj(numer.strip())
        except ValueError:
            QMessageBox.warning(self, tytul, f"Podaj numer, a nie {numer.strip()!r}.")
            return
        powod, ok = QInputDialog.getText(self, tytul, "Dlaczego wpis jest błędny:")
        if not ok or not powod.strip():
            return
        odpowiedz = QMessageBox.question(
            self,
            tytul,
            f"Anulować {opis} {numer.strip()}? Wpis zostaje z numerem i kwotami, nie wchodzi do JPK ani do "
            "limitu zwolnienia. Cofnięcia nie ma.",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            id_polecenia,
            potwierdzone_w_dialogu(
                self._watek,
                partial(funkcja, **{argument: wartosc}, powod=powod.strip()),
            ),
            opis=f"{tytul} {numer.strip()}",
        )

    def _anuluj_przemieszczenie(self) -> None:
        self._anuluj_wpis(
            tytul="Anuluj przemieszczenie",
            pytanie_numeru="Numer przemieszczenia (WEW/RRRR/NNNN):",
            konwertuj=str,
            id_polecenia=_POL_ANULUJ_PRZEMIESZCZENIE,
            funkcja=polecenia.anuluj_przemieszczenie,
            argument="dowod",
            opis="przemieszczenie",
        )

    def _dowod_przemieszczenia(self) -> None:
        dialog = PrzemieszczenieDowodDialog(parent=self)
        if dialog.exec() != PrzemieszczenieDowodDialog.DialogCode.Accepted:
            return
        parametry = dialog.parametry()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DOWOD_PRZEMIESZCZENIA,
            partial(
                polecenia.zapisz_dowod_przemieszczenia,
                numer=parametry["numer"],
                data_otrzymania=parametry["data_otrzymania"],
                dokument=parametry["dokument"],
            ),
            opis=f"Dowód wywozu przemieszczenia {parametry['numer']}",
        )

    def _stawka_przemieszczenia(self) -> None:
        dialog = PrzemieszczenieStawkaDialog(parent=self)
        if dialog.exec() != PrzemieszczenieStawkaDialog.DialogCode.Accepted:
            return
        parametry = dialog.parametry()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_STAWKA_PRZEMIESZCZENIA,
            partial(
                polecenia.zapisz_stawke_przemieszczenia,
                numer=parametry["numer"],
                stawka_vat=parametry["stawka_vat"],
            ),
            opis=f"Stawka krajowa przemieszczenia {parametry['numer']}",
        )

    def _wycofaj_dostawe_art17(self) -> None:
        """Wycofanie dostawy z art. 17 zaznaczonej faktury zakupu: ta sama funkcja co `rejestr-vat
        dostawa-art17-anuluj` i strona."""
        self._wycofaj_zakup_poza_ksef(_POL_WYCOFAJ_DOSTAWE_ART17)

    def _wycofaj_import_uslug(self) -> None:
        """Wycofanie importu usług zaznaczonej faktury zakupu: ta sama funkcja co `rejestr-vat import-uslug-anuluj`
        i strona."""
        self._wycofaj_zakup_poza_ksef(_POL_WYCOFAJ_IMPORT_USLUG)

    def _wycofaj_zakup_poza_ksef(self, id_polecenia: str) -> None:
        """Wspólne pytania przed wycofaniem zakupu spoza KSeF. Storno kosztu w KPiR wchodzi w miesiąc podanej daty,
        a zapłaty z wyciągu się rozpinają (ich różnice kursowe stornują się w późniejszym z miesięcy:
        wycofania albo zapłaty)."""
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None:
            return
        tytul = _tytul_wycofania(id_polecenia)
        tekst_daty, ok = QInputDialog.getText(
            self,
            tytul,
            "Data wycofania (RRRR-MM-DD). Storno kosztu wchodzi w ten miesiąc, który musi być otwarty: koszty do ich "
            "wysokości, nadwyżka do przychodu (kol. 10). Odmowa, gdy miesiąc obowiązku VAT zakupu albo miesiąc storna "
            "jest zamknięty. Zapłaty z wyciągu są rozpinane, a ich różnice kursowe stornują się w miesiącu późniejszej z dat: "
            "wycofania albo zapłaty:",
        )
        if not ok or not tekst_daty.strip():
            return
        powod, ok = QInputDialog.getText(self, tytul, "Powód wycofania (trafi do rejestru VAT i dziennika):")
        if not ok or not powod.strip():
            return
        # Wycofanie nie ma cofnięcia, więc pyta tak/nie z numerem faktury i datą, jak `_anuluj_wpis`.
        odpowiedz = QMessageBox.question(
            self,
            tytul,
            tresc_pytania_wycofania(
                import_uslug=id_polecenia == _POL_WYCOFAJ_IMPORT_USLUG,
                numer=wiersz.numer_faktury,
                data=tekst_daty.strip(),
            ),
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._wyslij_wycofanie(wiersz.id, tekst_daty.strip(), powod.strip(), pol_id=id_polecenia)

    def _wyslij_wycofanie(
        self, faktura_id: int, data: str, powod: str, *, potwierdzam_inny_rok: bool = False, pol_id: str | None = None
    ) -> None:
        """Jedno wejście do wycofania zakupu spoza KSeF: pierwsze wysłanie i ponowienie po potwierdzeniu storna w innym
        roku. Ponowienie nie podaje `pol_id`, więc bierze polecenie z pierwszego wysłania."""
        if pol_id is not None:
            self._wycofanie_pol = pol_id
        self._wycofanie_czeka = (faktura_id, data, powod)
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            self._wycofanie_pol,
            potwierdzone_w_dialogu(
                self._watek,
                partial(
                    polecenia.wycofaj_zakup_poza_ksef,
                    faktura_zakupu_id=faktura_id,
                    data_storna=data,
                    powod=powod,
                    rodzaj=_rodzaj_wycofania(self._wycofanie_pol),
                    potwierdzam_inny_rok=potwierdzam_inny_rok,
                ),
            ),
            opis=f"{_tytul_wycofania(self._wycofanie_pol)} (id {faktura_id})",
        )

    def _anuluj_call_off(self) -> None:
        self._anuluj_wpis(
            tytul="Anuluj wysyłkę call-off",
            pytanie_numeru="Numer wysyłki call-off:",
            konwertuj=int,
            id_polecenia=_POL_ANULUJ_CALL_OFF,
            funkcja=polecenia.anuluj_call_off,
            argument="call_off_id",
            opis="wysyłkę call-off",
        )

    def _anuluj_zdarzenie_call_off(self) -> None:
        self._anuluj_wpis(
            tytul="Anuluj przejęcie albo powrót call-off",
            pytanie_numeru="Numer zdarzenia (podany przy zapisie przejęcia albo powrotu):",
            konwertuj=int,
            id_polecenia=_POL_ANULUJ_ZDARZENIE_CALL_OFF,
            funkcja=polecenia.anuluj_zdarzenie_call_off,
            argument="zdarzenie_id",
            opis="zdarzenie",
        )

    def _pokaz_wynik_zagraniczny(self, wynik) -> None:
        QMessageBox.information(
            self,
            "Zaksięgowano",
            f"Zaksięgowano jako kpir_wpis id={wynik.kpir_wpis_id}, koszt {wynik.koszt_pln} zł.\n"
            f"{wynik.opis_vat}\n{wynik.opis_kosztu}",
        )

    def _pokaz_wynik_zadekretowania(self, wynik) -> None:
        tresc = f"Zadekretowano: dekret {wynik.dekret_id}."
        # Ten sam zapis co CLI i strona: kurs z tabelą i dniem, a rejestr VAT zakupu zawsze zasilony.
        if wynik.kurs is not None:
            zrodlo = "z faktury" if wynik.kurs.zrodlo == "faktura" else "z NBP dla dnia operacji"
            tresc += (
                f"\nKurs {wynik.kurs.waluta} {str(wynik.kurs.kurs).replace('.', ',')} "
                f"(tabela {wynik.kurs.tabela}, dzień kursu {wynik.kurs.data_kursu.isoformat()}, {zrodlo})."
            )
        tresc += f"\nZasilono rejestr VAT (zakup): id={wynik.rejestr_vat_id}."
        if wynik.informacja is not None:
            tresc += f"\n{wynik.informacja}"
        QMessageBox.information(self, "Zadekretowano", tresc)
