"""Ekran "VAT i JPK": rejestry
VAT sprzedaży/zakupu za okres, generowanie JPK_V7M i JPK_PKPiR (z
walidacją wobec schemy — dzieje się WEWNĄTRZ `jpk.v7m.generuj`/`jpk.pkpir
.generuj`, ten ekran tylko woła i pokazuje wynik albo błąd), uzgodnienie
KPIR<->JPK, wysyłka do e-bramki z potwierdzeniem i odbiór UPO.

Wątek interfejsu (ten moduł) NIGDY nie dotyka bazy i NIGDY nie liczy
żadnej kwoty samo — wszystkie sumy (P_37..P_62,
kwoty K_xx per wiersz rejestru) pochodzą gotowe z `jpk.dane.DaneOkresuJPK`
(przez `gui.polecenia`), ten ekran wyłącznie formatuje je przez
`core.kwoty.formatuj_kwote` i układa w tabelach/etykietach.

Status VAT jest faktem domenowym, nie wyliczeniem. Firma, która nie
jest czynnym podatnikiem VAT, ma puste rejestry nie dlatego, że nie było
sprzedaży — ekran mówi to wprost banerem u góry, ZANIM użytkownik zdąży
zapytać, dlaczego rejestry są puste. Wyjątek od zasady „pusta tabela
ustępuje wyjaśnieniu” dla `_tabela_sprzedaz`/`_tabela_zakup`
jest świadomy — ten baner JEST już
odpowiedzią "czemu pusto", więc `PustyStan` per tabela powtarzałby to
samo zdanie drugi raz.

## Skąd baner bierze status VAT

Baner idzie przez `polecenia.pobierz_status_vat_biezacy`
(`uslugi.zwolnienie_vat.status_vat_na_dzien`: profil podatkowy PIERWSZEŃSTWEM
nad `config.toml`, a przy utracie zwolnienia `utrata` albo `nieustalony`) — jak KAŻDE inne czytanie
tego ekranu, przez wątek roboczy, nie synchronicznie w konstruktorze.
Źródłem jest kartoteka: `profil_podatkowy` (JDG) albo `profil_vat_spolki`
(spółka). `config.toml` jest zapasowy i obowiązuje tylko dla dni, których
żadna kartoteka nie obejmuje; ekran o tym nie zakłada sam.

## Stan 6 — bramka JPK niedostępna

Jedyne wywołanie sieciowe na tym ekranie to `_wyslij` (wysyłka JPK_V7M do
e-bramki MF) — rejestry, generacja plików i uzgodnienie czytają wyłącznie
bazę lokalną. Gdy bramka nie odpowiada (zerwane połączenie, timeout, DNS;
usługa oddaje `VatJpkError` z kodem `KOD_WYNIK_NIEZNANY`), `uslugi.jpk.wyslij_v7m_i_zapisz` zostawia próbę
OTWARTĄ (`proba_wysylki_jpk.zakonczono_ts IS NULL`) zamiast zapisać wynik —
program nie wie, czy żądanie dotarło do urzędu (komentarz w
`uslugi/jpk.py`: timeout i zerwane połączenie wyglądają po stronie klienta
identycznie). `_blad` odróżnia to od zwykłej odmowy bramki (`jpk.bramka`)
(bramka ODPOWIEDZIAŁA odrzuceniem i zapisuje wiersz 'odrzucone' w
`jpk_v7m_wysylka`, to zwykły błąd domenowy, stan 5; próba zostaje otwarta): dla `KOD_WYNIK_NIEZNANY`
ekran NIE pokazuje modalnego okna, tylko trwałe zdanie przy przycisku
`Wyślij do e-bramki` i wyłącza go, żeby nie dać wysłać na ślepo drugi raz.
Rejestry i wygenerowany plik XML zostają na ekranie bez zmian — to dane
lokalne, nieznane bramce nic o nich nie ubywa."""

from __future__ import annotations

import hashlib
from datetime import date

from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import polecenia
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki.maly_podatnik import KursMalego
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.dialogi_jpk import PodgladJPKDialog, PotwierdzenieWysylkiJPKDialog
from eliczydlo.gui.dialogi_korekty_vat import PanelKorektVat
from eliczydlo.gui.dialogi_vat_spolki import PanelKartotekiVatSpolki
from eliczydlo.gui.pliki_zdalne import PanelPlikowSerwera, opis_pliku
from eliczydlo.gui.uklady import RzadZawijany
from eliczydlo.gui.powloka import naglowek_ekranu, zastosuj_wyglad_tabeli
from eliczydlo.gui.stan_aplikacji import StanAplikacji, dolna_granica_roku
from eliczydlo.uslugi import okres as uslugi_okres
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import potwierdzone_w_dialogu
from eliczydlo.jpk.dane import ZWROTY_NADWYZKI, DaneOkresuJPK
from eliczydlo.jpk.podglad import PodgladJPK, PodgladUPO
from eliczydlo.jpk.pkpir import WynikGeneracjiPKPIR
from eliczydlo.jpk.st import WynikGeneracjiST
from eliczydlo.jpk.uzgodnienie import RaportUzgodnienia
from eliczydlo.jpk.v7k import WYKLUCZENIA_KWARTALNE, WynikGeneracjiV7K
from eliczydlo.jpk.v7m import WynikGeneracji
from eliczydlo.uslugi.jpk import (
    KOD_WYNIK_NIEZNANY,
    NAZWA_NALICZONEGO_MIESIACA,
    UWAGA_SRODOWISKO_TEST,
    PodgladV7,
    WynikWysylkiIZapisu,
    srodowisko_wysylki_jpk,
)
from eliczydlo.uslugi.korekty_vat import OPCJE_ZWROTU
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe
from eliczydlo.uslugi.maly_podatnik import zdanie_kursu

_POL_STATUS_VAT = "vat_jpk_status_vat"
_POL_REJESTRY = "vat_jpk_rejestry"
_POL_METODA = "vat_jpk_metoda"
_POL_STAN_PROB = "vat_jpk_stan_prob"
_POL_GENERUJ_V7M = "vat_jpk_generuj_v7m"
_POL_GENERUJ_PKPIR = "vat_jpk_generuj_pkpir"
_POL_GENERUJ_ST = "vat_jpk_generuj_st"
_POL_EKSPORT_REJESTRU = "vat_jpk_eksport_rejestru"
_POL_UZGODNIJ = "vat_jpk_uzgodnij"
_POL_ZAKUPY = "vat_jpk_zakupy_przed_utrata"
_POL_ZWIAZEK = "vat_jpk_zwiazek_zakupu"
_POL_WYSLIJ = "vat_jpk_wyslij"
_POL_ZAMKNIJ_PROBE = "vat_jpk_zamknij_probe"
_POL_DOPYTAJ_STATUS = "vat_jpk_dopytaj_status"
_POL_NADWYZKA_OTWARCIA = "vat_jpk_nadwyzka_otwarcia"
_POL_PODGLAD_JPK = "vat_jpk_podglad_jpk"
_POL_PODGLAD_JPK_PLIK = "vat_jpk_podglad_jpk_plik"
_POL_PODGLAD_ZAPISU = "vat_jpk_podglad_zapisu"
_POL_PODGLAD_UPO = "vat_jpk_podglad_upo"
_POL_PODGLAD_UPO_PLIK = "vat_jpk_podglad_upo_plik"
_POL_PROG_KOREKTY = "vat_jpk_prog_uzasadnienia_korekty"
_POL_KURS = "vat_jpk_kurs_malego"
_POL_KURS_ODCZYT = "vat_jpk_kurs_odczyt"
_POL_ZEROWA = "vat_jpk_zerowa_sprzedaz"
_POL_ZEROWA_COFNIJ = "vat_jpk_zerowa_sprzedaz_cofnij"

_NAGLOWKI_SPRZEDAZ = ("Lp", "Kontrahent", "NIP", "Dokument", "Data", "Nr KSeF", "Kwoty wg stawek")
_NAGLOWKI_ZAKUP = ("Lp", "Dostawca", "NIP", "Dokument", "Data zakupu", "Nr KSeF", "Kwoty wg stawek")

#: Kolumna z opisem kwot (ostatnia) jest jedyną o nieprzewidywalnie
#: długiej treści — rozciąga się, reszta dopasowuje szerokość do
#: zawartości (ten sam wzorzec nagłówków co pozostałe ekrany
#: tabelaryczne — nagłówki kolumn nie mogą się ucinać w połowie słowa).
_KOLUMNA_ROZCIAGANA = 6

#: Dodatek na etykietę statusu VAT, gdy metody JPK nie wolno wybrać
#: (tri-stan `podatki.profil.jpk_kwartalny` = `None`): komunikat odmowy
#: wyboru formularza z tym, co uzupełnić (reguła twarda 5).
_BRAK_METODY_HTML = (
    "<br><b>Program nie może rozstrzygnąć metody JPK</b> — żaden profil "
    "podatkowy obejmujący cały wybrany okres nie mówi „czynny” z "
    "częstotliwością (miesięczna albo kwartalna, art. 99 ust. 2 i 3 ustawy "
    "o VAT, Dz.U. 2026 poz. 1263). Generowanie, podgląd i wysyłka JPK są "
    "wyłączone. CO UZUPEŁNIĆ: ekran kartoteki „Profile podatkowe” — dodaj "
    "profil czynnego podatnika obejmujący ten okres. "
    + podatki_profil.ZDANIE_O_ZMIANIE_METODY
)

#: To samo dla spółki: ekranu „Profile podatkowe” nie ma w jej menu, a status VAT i częstotliwość JPK trzyma
#: kartoteka na tym ekranie (jak `uslugi.jpk._co_uzupelnic`).
_BRAK_METODY_SPOLKI_HTML = (
    "<br><b>Kartoteka statusu VAT spółki nie rozstrzyga metody JPK za wybrany okres</b>: żaden wpis nie obejmuje "
    "całego okresu jako czynny z częstotliwością (miesięczna albo kwartalna, art. 99 ust. 2 i 3 ustawy o VAT). "
    "Generowanie, podgląd i wysyłka JPK są wyłączone. CO UZUPEŁNIĆ: zapisz wpis czynnego podatnika obejmujący ten "
    "okres albo, gdy wpis już jest, uzupełnij go przyciskiem „Popraw wpis od tej daty”."
)


def _brak_metody_okno(cfg: Konfiguracja) -> str:
    """Komunikat przycisku, gdy metody JPK za wybrany okres nie ma. Spółka wskazuje panel kartoteki na tym ekranie,
    firma swój profil podatkowy."""
    if prowadzi_ksiegi_handlowe(cfg):
        return (
            "Kartoteka statusu VAT spółki nie rozstrzyga metody JPK za wybrany okres — program "
            "nie może rozstrzygnąć metody (miesięczna albo kwartalna, art. 99 "
            "ust. 2 i 3 ustawy o VAT). CO UZUPEŁNIĆ: zapisz wpis czynnego podatnika obejmujący ten okres "
            "albo, gdy wpis już jest, uzupełnij go przyciskiem „Popraw wpis od tej daty”."
        )
    return (
        "Brak profilu podatkowego obejmującego cały wybrany okres — program "
        "nie może rozstrzygnąć metody (miesięczna albo kwartalna, art. 99 "
        "ust. 2 i 3 ustawy o VAT). Uzupełnij profil w kartotece (ekran "
        "„Profile podatkowe”)."
    )


#: Metody JPK za wybrany okres jeszcze nie czytano (otwarcie ekranu, zmiana okresu albo firmy). To nie jest
#: „brak profilu”: o profilu ekran mówi dopiero po odpowiedzi z bazy.
_METODA_NIESPRAWDZONA = "niesprawdzona"
_NIESPRAWDZONA_HTML = (
    "<br>Metoda JPK (miesięczna albo kwartalna) zostanie odczytana po kliknięciu „Pokaż rejestry” "
    "dla wybranego okresu."
)

#: Dodatek na etykietę statusu VAT, gdy profil mówi zwolniony albo
#: niezarejestrowany: to samo zdanie co Płatności i Wyliczenia, bez prośby o profil.
_NIE_DOTYCZY_HTML = (
    "<br>" + podatki_profil.TEKST_VAT_NIE_DOTYCZY + " Generowanie, podgląd i "
    "wysyłka JPK są wyłączone."
)
#: To samo dla spółki: zwolnienie albo brak rejestracji bierze się z kartoteki statusu VAT, nie z profilu.
_NIE_DOTYCZY_SPOLKI_HTML = (
    "<br>" + podatki_profil.TEKST_VAT_NIE_DOTYCZY_SPOLKI + " Generowanie, podgląd i "
    "wysyłka JPK są wyłączone."
)

#: Dodatek na etykietę statusu VAT przy metodyce kwartalnej: zdanie o wyłączeniach
#: z metody (`jpk.v7k.WYKLUCZENIA_KWARTALNE`). Naruszenia obowiązku z art. 19a ustawy
#: Prawo przedsiębiorców program nie sprawdzi, bo nie trzyma o tym danych, więc mówi
#: to zamiast milczeć. Pozostałe wyjątki sprawdza przed generacją.
_WYKLUCZENIA_HTML = f"<br>{WYKLUCZENIA_KWARTALNE}"


def _tekst_uwag(uwagi: tuple[str, ...]) -> str:
    """Uwagi o pozycjach, które w pliku są albo informacyjnie wypadają z okresu. Nie są pozycjami poza JPK."""
    if not uwagi:
        return ""
    return "\n\nUwagi o pozycjach:\n" + "\n".join(f"- {uwaga}" for uwaga in uwagi)


def _tekst_zwrotu(dane: DaneOkresuJPK) -> str:
    """P_54 z terminem zwrotu, gdy nadwyżka idzie do zwrotu; pusty napis, gdy nie. Ta sama reguła co w
    potwierdzeniu wysyłki (`dialogi_jpk`), więc komunikat po generacji i potwierdzenie mówią to samo."""
    if dane.zwrot_termin is None or not dane.p_54_zwrot:
        return ""
    return (
        f"\nZwrot nadwyżki (P_54): {formatuj_kwote(dane.p_54_zwrot)} zł, "
        f"wskazany w polu {ZWROTY_NADWYZKI[dane.zwrot_termin]}"
    )


def _kwoty_wg_stawek(kwoty: dict) -> str:
    """Renderuje słownik K_xx -> Decimal (już policzony przez domenę,
    `jpk.dane.WierszSprzedazy`/`WierszZakupu`) jako jeden napis — WYŁĄCZNIE
    formatowanie (`formatuj_kwote` per pojedyncza wartość), zero sumowania
    czy innej arytmetyki po stronie GUI."""
    if not kwoty:
        return "(brak)"
    return ", ".join(f"{kod.upper()}={formatuj_kwote(wartosc)}" for kod, wartosc in sorted(kwoty.items()))


class OknoPodgladuJpk(QDialog):
    """Okno podglądu JPK przed zapisem: kwoty P_38-P_53, uwagi i SHA-256 z tej samej usługi co strona i CLI.
    „Zapisz plik” zamyka okno z wynikiem akceptacji; zapis z tym podglądem woła ekran. Osobna klasa, żeby
    kolejne ekrany (np. wysyłka) mogły pokazać ten sam podgląd."""

    def __init__(self, rodzic: QWidget, podglad: PodgladV7) -> None:
        super().__init__(rodzic)
        self.setWindowTitle(f"Podgląd {podglad.rodzaj} za {podglad.okres}")
        uklad = QVBoxLayout(self)
        uklad.addWidget(QLabel("Nic jeszcze nie zapisano. Zapis zapisze dokładnie ten plik."))
        formularz = QFormLayout()
        formularz.addRow("Cel złożenia", QLabel("korekta" if podglad.cel_zlozenia == 2 else "pierwsze złożenie"))
        if podglad.zwrot_termin is not None:
            formularz.addRow("Termin zwrotu", QLabel(dict(OPCJE_ZWROTU)[podglad.zwrot_termin]))
        # Kwoty P_38-P_53 są razem albo wszystkie brak (plik bez deklaracji), więc sprawdzam wszystkie cztery.
        if podglad.p_38 is None or podglad.p_48 is None or podglad.p_51 is None or podglad.p_53 is None:
            formularz.addRow("Kwoty deklaracji", QLabel("brak, plik za ten miesiąc nie niesie deklaracji kwartalnej"))
        else:
            formularz.addRow("P_38 (podatek należny)", QLabel(f"{formatuj_kwote(podglad.p_38)} zł"))
            formularz.addRow("P_48 (podatek naliczony)", QLabel(f"{formatuj_kwote(podglad.p_48)} zł"))
            formularz.addRow("P_51 (do zapłaty)", QLabel(f"{formatuj_kwote(podglad.p_51)} zł"))
            formularz.addRow("P_53 (nadwyżka naliczonego)", QLabel(f"{formatuj_kwote(podglad.p_53)} zł"))
        formularz.addRow("Data wytworzenia", QLabel(podglad.data_wytworzenia))
        formularz.addRow("SHA-256 pliku", QLabel(podglad.sha256))
        uklad.addLayout(formularz)
        for uwaga in podglad.uwagi:
            etykieta = QLabel(uwaga)
            etykieta.setWordWrap(True)
            uklad.addWidget(etykieta)
        przyciski = QHBoxLayout()
        anuluj = QPushButton("Anuluj")
        anuluj.clicked.connect(self.reject)
        zapisz = QPushButton("Zapisz plik")
        zapisz.setDefault(True)
        zapisz.clicked.connect(self.accept)
        przyciski.addStretch(1)
        przyciski.addWidget(anuluj)
        przyciski.addWidget(zapisz)
        uklad.addLayout(przyciski)


class _ModelRejestruSprzedaz(QAbstractTableModel):
    def __init__(self, wiersze: tuple = (), parent=None) -> None:
        super().__init__(parent)
        self._wiersze = wiersze

    def ustaw_wiersze(self, wiersze: tuple) -> None:
        self.beginResetModel()
        self._wiersze = wiersze
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._wiersze)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(_NAGLOWKI_SPRZEDAZ)

    def headerData(self, sekcja, orientacja, rola=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientacja == Qt.Orientation.Horizontal and rola == Qt.ItemDataRole.DisplayRole:
            return _NAGLOWKI_SPRZEDAZ[sekcja]
        return None

    def flags(self, index: QModelIndex | QPersistentModelIndex):  # noqa: N802
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def data(self, index: QModelIndex | QPersistentModelIndex, rola=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if not index.isValid() or rola != Qt.ItemDataRole.DisplayRole:
            return None
        w = self._wiersze[index.row()]
        mapowanie = (
            str(w.lp),
            w.nazwa_kontrahenta,
            w.nr_kontrahenta or "",
            w.dowod_sprzedazy,
            w.data_wystawienia,
            w.nr_ksef or w.znacznik or "brak znacznika",
            _kwoty_wg_stawek(w.kwoty),
        )
        return mapowanie[index.column()]


class _ModelRejestruZakup(QAbstractTableModel):
    def __init__(self, wiersze: tuple = (), parent=None) -> None:
        super().__init__(parent)
        self._wiersze = wiersze

    def ustaw_wiersze(self, wiersze: tuple) -> None:
        self.beginResetModel()
        self._wiersze = wiersze
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._wiersze)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(_NAGLOWKI_ZAKUP)

    def headerData(self, sekcja, orientacja, rola=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientacja == Qt.Orientation.Horizontal and rola == Qt.ItemDataRole.DisplayRole:
            return _NAGLOWKI_ZAKUP[sekcja]
        return None

    def flags(self, index: QModelIndex | QPersistentModelIndex):  # noqa: N802
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def data(self, index: QModelIndex | QPersistentModelIndex, rola=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if not index.isValid() or rola != Qt.ItemDataRole.DisplayRole:
            return None
        w = self._wiersze[index.row()]
        mapowanie = (
            str(w.lp),
            w.nazwa_dostawcy,
            w.nr_dostawcy or "",
            w.dowod_zakupu,
            w.data_zakupu,
            w.nr_ksef or w.znacznik or "brak znacznika",
            _kwoty_wg_stawek(w.kwoty),
        )
        return mapowanie[index.column()]


class EkranVatJpk(QWidget):
    def __init__(
        self,
        cfg: Konfiguracja,
        watek: WatekBazy,
        stan: StanAplikacji,
        parent=None,
        *,
        http_klient_testowy: object | None = None,
    ) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._okres_miesiaca = uslugi_okres.miesiac_startowy(cfg, date.today())
        self._watek = watek
        #: Powłoka okna — wiązana LENIWIE, przy pierwszym
        #: zleceniu (patrz `dialogi.PowlokaEkranu`). Od tej pory każde
        #: zlecenie idzie przez `self._kontekst.wyslij(self._watek, ...)`
        #: zamiast `self._watek.wykonaj`, a każda odpowiedź jest
        #: sprawdzana `przyjmij` — inaczej wynik zlecony dla podmiotu A
        #: wpadałby na ekran opisany podmiotem B.
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony, na_odswiezenie_kopii=self._zapytaj_o_status_vat
        )
        self._stan = stan
        self._http_klient_testowy = http_klient_testowy
        self._ostatni_wynik_v7m: WynikGeneracji | None = None
        #: Metoda podatnika dla pokazanego okresu — TRI-STAN
        #: `podatki.profil.jpk_kwartalny`: True JPK_V7K, False JPK_V7M,
        #: None metody nie wolno wybrać (brak profilu obejmującego cały
        #: okres). Czytana razem z rejestrami, ustawiana w `_ustaw_metode`.
        self._kwartalna: bool | None = None
        #: Okres, za który poszło ostatnie pytanie o metodę. Odpowiedź dla innego okresu (użytkownik zmienił pole) nie ustawia metody.
        self._okres_metody: str | None = None
        #: Okres, za który poszło ostatnie pytanie o nierozstrzygnięte próby wysyłki, i okres wiszącej próby na ekranie.
        self._okres_zapytania_stanu: str | None = None
        # Rodzaje JPK z nierozstrzygniętą próbą za pokazany okres (odpowiedź bazy, nie pole ekranu).
        self._otwarte_rodzaje: tuple[str, ...] = ()
        self._okres_stanu: str | None = None
        #: Błąd wysyłki, którego skutek (czy próba wisi) czyta się z bazy; pokazany dopiero po odpowiedzi o stan.
        self._blad_wysylki_oczekujacy: BaseException | None = None
        #: Okres i kwota ostatniego zapisu nadwyżki. Usługa oddaje tylko poprzednią kwotę, a komunikat ma też okres i nową.
        self._nadwyzka_wyslana: tuple[str, str] = ("", "")
        self._ostatni_wynik_v7k: WynikGeneracjiV7K | None = None
        #: Dane okresu pokazane na ekranie. Napis sum zależy od metody, a ta przychodzi osobną odpowiedzią.
        self._dane_okresu: DaneOkresuJPK | None = None
        #: Okres i rodzaj ostatniej wysyłki, która poszła do bramki. Zdanie o wiszącej próbie i zamknięcie
        #: biorą okres stąd, a nie z wygenerowanego pliku: generacja innego miesiąca w międzyczasie go nie zmienia.
        self._zlecona_wysylka: tuple[str, str] | None = None
        #: Rodzaj ostatniego zlecenia JPK (podgląd albo wysyłka). Etykieta odpowiedzi
        #: czyta TEN rodzaj, a nie `self._kwartalna`: metoda może się zmienić, zanim
        #: odpowiedź wróci, i etykieta mówiłaby wtedy o innym pliku niż wysłany.
        self._rodzaj_zlecenia: str = "JPK"
        #: Ostatni status VAT i dodatek metody — składane w
        #: `_przelicz_etykieta_status`, bo obie odpowiedzi idą osobnymi
        #: zleceniami i nadpisywałyby sobie nawzajem jedno pole.
        self._status_vat: str | None = None
        self._dodatek_metody: str = ""

        # Cały ekran w `QScrollArea` (wzorem `podatki.py`): rejestry, JPK_PKPiR
        # i PIT-36L razem nie mieszczą się w budżecie stosu ekranów (1180x820
        # daje ~681 px w pionie i 928 px w poziomie). Treść zostaje osiągalna
        # przewijaniem, a `Ignored` w pionie nie pozwala jej zawyżać minimum okna.
        uklad_zewnetrzny = QVBoxLayout(self)
        uklad_zewnetrzny.setContentsMargins(0, 0, 0, 0)
        przewijanie = QScrollArea()
        przewijanie.setObjectName("vat_jpk_przewijanie")
        przewijanie.setWidgetResizable(True)
        przewijanie.setFrameShape(QScrollArea.Shape.NoFrame)
        przewijanie.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Ignored)
        wnetrze = QWidget()
        przewijanie.setWidget(wnetrze)
        uklad_zewnetrzny.addWidget(przewijanie)

        uklad = QVBoxLayout(wnetrze)
        uklad.addWidget(naglowek_ekranu("VAT i JPK"))

        self._etykieta_status_vat = QLabel("Sprawdzanie statusu VAT…")
        self._etykieta_status_vat.setWordWrap(True)
        self._etykieta_status_vat.setObjectName("vat_jpk_status_vat")
        uklad.addWidget(self._etykieta_status_vat)

        # Tor ksiąg handlowych: panel sam się chowa u JDG i wtedy nie czyta niczego.
        self._panel_vat_spolki = PanelKartotekiVatSpolki(cfg, watek)
        uklad.addWidget(self._panel_vat_spolki)

        # Korekty odliczenia (pojazd, zmiana przeznaczenia, ulga na złe długi): te same
        # funkcje co CLI `korekty-vat` i strona.
        self._panel_korekty = PanelKorektVat(cfg, watek)
        uklad.addWidget(self._panel_korekty)

        # --- Rejestry VAT + JPK_V7M za okres ---

        self._pole_okres = QLineEdit()
        self._pole_okres.setPlaceholderText("RRRR-MM")
        # Uzasadnienie korekty: wymagane przy nadpłacie ponad próg z art. 81 § 2b OP.
        # Puste przy pierwszym złożeniu; usługa odmawia, gdy go brakuje.
        self._pole_uzasadnienia = QLineEdit()
        self._pole_uzasadnienia.setPlaceholderText(
            "Uzasadnienie korekty (tylko przy nadpłacie ponad próg z art. 81 § 2b OP)"
        )
        self._przycisk_pokaz = QPushButton("Pokaż rejestry")
        self._przycisk_generuj_v7m = QPushButton("Generuj JPK_V7M")
        self._wybor_zwrotu = QComboBox()
        self._wybor_zwrotu.setObjectName("vat_jpk_zwrot")
        self._wybor_zwrotu.setToolTip("Co zrobić z nadwyżką podatku naliczonego z P_53 (art. 87 ustawy o VAT).")
        for wartosc, napis in OPCJE_ZWROTU:
            self._wybor_zwrotu.addItem(napis, wartosc)
        self._przycisk_uzgodnij = QPushButton("Uzgodnij KPIR ↔ JPK")
        self._przycisk_podglad_jpk = QPushButton("Podgląd JPK_V7M")
        self._przycisk_podglad_jpk_plik = QPushButton("Podgląd z pliku…")
        self._przycisk_podglad_upo = QPushButton("Podgląd UPO")
        self._przycisk_podglad_upo_plik = QPushButton("Podgląd UPO z pliku…")
        self._przycisk_wyslij = QPushButton("Wyślij do e-bramki")
        self._przycisk_wyslij.setEnabled(False)
        # Stan „Wyślij” sprzed zapisu z podglądu: po odmowie zapisu wraca ten, a nie zgadywany.
        self._wyslij_przed_zapisem = False
        self._przycisk_wyslij.setToolTip(
            "Wymaga najpierw wygenerowania JPK_V7M dla tego samego okresu."
        )
        # JEDEN przycisk pierwszorzędny na ekran — wysyłka
        # do e-bramki jest celem końcowym całego ekranu (generowanie i
        # uzgadnianie prowadzą właśnie do niej), nie krokiem pośrednim.
        self._przycisk_wyslij.setProperty("rola", "glowny")

        pasek_okres = QHBoxLayout()
        pasek_okres.addWidget(QLabel("Okres (RRRR-MM):"))
        pasek_okres.addWidget(self._pole_okres)
        pasek_okres.addWidget(self._przycisk_pokaz)
        pasek_okres.addWidget(self._przycisk_generuj_v7m)
        pasek_okres.addStretch()
        pasek_okres.addWidget(self._przycisk_wyslij)
        # Zwrot nadwyżki i uzgodnienie w osobnym wierszu: w pasku okresu rozsadzały szerokość ekranu.
        pasek_zwrotu = QHBoxLayout()
        pasek_zwrotu.addWidget(self._wybor_zwrotu)
        pasek_zwrotu.addWidget(self._przycisk_uzgodnij)
        #: Uzgodnienie zestawia KPiR, której spółka z o.o. nie prowadzi: przycisk tylko tam, gdzie jest KPiR.
        self._przycisk_uzgodnij.setVisible(not prowadzi_ksiegi_handlowe(cfg))
        pasek_zwrotu.addStretch()

        #: Stan 6 — bramka JPK nie odpowiedziała, wysyłka nie ma
        #: rozstrzygnięcia (patrz docstring modułu, sekcja „Stan 6").
        #: Ukryta, dopóki taki przypadek naprawdę nie zajdzie — nie jest
        #: to miejsce na komunikat „wszystko OK".
        self._etykieta_stan_wysylki = QLabel()
        self._etykieta_stan_wysylki.setWordWrap(True)
        self._etykieta_stan_wysylki.setObjectName("vat_jpk_stan_wysylki")
        self._etykieta_stan_wysylki.setVisible(False)
        # Zamknięcie próby jako odrzuconej: dostępne tylko przy nierozstrzygniętej wysyłce, po
        # sprawdzeniu w e-Urzędzie (patrz `_zamknij_probe`).
        self._przycisk_zamknij_probe = QPushButton("Zamknij próbę wysyłki…")
        self._przycisk_zamknij_probe.setObjectName("vat_jpk_zamknij_probe_przycisk")
        self._przycisk_zamknij_probe.setVisible(False)
        self._przycisk_zamknij_probe.clicked.connect(self._zamknij_probe)
        self._watek.router_bledow.zarejestruj(_POL_ZAMKNIJ_PROBE, self._blad_zamkniecia_probe)
        # Dopytanie bramki o status wysyłki przerwanej po otwarciu sesji (numer referencyjny z próby).
        self._przycisk_dopytaj_status = QPushButton("Dopytaj bramkę o status wysyłki")
        self._przycisk_dopytaj_status.setObjectName("vat_jpk_dopytaj_status_przycisk")
        self._przycisk_dopytaj_status.setVisible(False)
        self._przycisk_dopytaj_status.clicked.connect(self._dopytaj_status)
        self._watek.router_bledow.zarejestruj(_POL_DOPYTAJ_STATUS, self._blad_dopytania_status)

        # Nadwyżka z poprzedniej deklaracji (P_39). Przyjęty przez urząd plik za poprzedni okres ma pierwszeństwo
        # przed wpisem, a wpis przed szkicem z programu. Bez wpisu i bez przyjętego pliku JPK za miesiąc, którego
        # poprzedni miesiąc nie jest w programie, nie powstaje (`ustaw_nadwyzke_otwarcia_jpk`).
        self._pole_nadwyzki = QLineEdit()
        self._pole_nadwyzki.setPlaceholderText("kwota w zł, także 0")
        self._pole_nadwyzki.setObjectName("vat_jpk_nadwyzka_pole")
        self._przycisk_nadwyzki = QPushButton("Zapisz nadwyżkę z poprzedniej deklaracji (P_39)")
        self._przycisk_nadwyzki.setObjectName("vat_jpk_nadwyzka_przycisk")
        self._przycisk_nadwyzki.clicked.connect(self._zapisz_nadwyzke_otwarcia)
        self._watek.router_bledow.zarejestruj(_POL_NADWYZKA_OTWARCIA, self._blad_nadwyzki_otwarcia)

        self._etykieta_sumy = QLabel()
        self._etykieta_sumy.setWordWrap(True)
        self._etykieta_sumy.setObjectName("vat_jpk_sumy")

        self._model_sprzedaz = _ModelRejestruSprzedaz()
        self._tabela_sprzedaz = QTableView()
        self._tabela_sprzedaz.setModel(self._model_sprzedaz)
        self._tabela_sprzedaz.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        self._dopasuj_naglowki(self._tabela_sprzedaz, len(_NAGLOWKI_SPRZEDAZ))

        self._model_zakup = _ModelRejestruZakup()
        self._tabela_zakup = QTableView()
        self._tabela_zakup.setModel(self._model_zakup)
        self._tabela_zakup.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        self._dopasuj_naglowki(self._tabela_zakup, len(_NAGLOWKI_ZAKUP))

        self._grupa_okres = QGroupBox("Rejestry VAT i JPK_V7M za okres")
        uklad_grupy_okres = QVBoxLayout(self._grupa_okres)
        uklad_grupy_okres.addLayout(pasek_okres)
        uklad_grupy_okres.addLayout(pasek_zwrotu)
        # Uzasadnienie korekty w osobnym wierszu: w pasku okresu rozsadzało szerokość ekranu.
        pasek_uzasadnienia = QHBoxLayout()
        pasek_uzasadnienia.addWidget(QLabel("Uzasadnienie korekty:"))
        pasek_uzasadnienia.addWidget(self._pole_uzasadnienia, 1)
        uklad_grupy_okres.addLayout(pasek_uzasadnienia)
        pasek_nadwyzki = QHBoxLayout()
        pasek_nadwyzki.addWidget(QLabel("Nadwyżka z poprzedniej deklaracji (zł):"))
        pasek_nadwyzki.addWidget(self._pole_nadwyzki, 1)
        pasek_nadwyzki.addWidget(self._przycisk_nadwyzki)
        uklad_grupy_okres.addLayout(pasek_nadwyzki)
        uklad_grupy_okres.addWidget(self._etykieta_stan_wysylki)
        uklad_grupy_okres.addWidget(self._przycisk_zamknij_probe)
        uklad_grupy_okres.addWidget(self._przycisk_dopytaj_status)
        uklad_grupy_okres.addWidget(self._etykieta_sumy)
        # Pliki zapisane przez serwer (tryb zdalny): pobranie do katalogu podręcznego i otwarcie.
        self._panel_v7m = PanelPlikowSerwera(watek, self, nazwa_rodzaju="JPK_V7M")
        self._panel_v7m.setObjectName("vat_jpk_v7m_serwera")
        uklad_grupy_okres.addWidget(self._panel_v7m)
        # Podgląd JPK_V7M w osobnym wierszu, tuż pod panelem plików JPK_V7M
        # (jak podgląd UPO niżej): cztery przyciski podglądu w jednym pasku
        # rozsadzałyby szerokość ekranu.
        pasek_podglad_jpk = QHBoxLayout()
        pasek_podglad_jpk.addWidget(self._przycisk_podglad_jpk)
        pasek_podglad_jpk.addWidget(self._przycisk_podglad_jpk_plik)
        pasek_podglad_jpk.addStretch()
        uklad_grupy_okres.addLayout(pasek_podglad_jpk)
        self._panel_upo = PanelPlikowSerwera(watek, self, nazwa_rodzaju="UPO")
        self._panel_upo.setObjectName("vat_jpk_upo_serwera")
        uklad_grupy_okres.addWidget(self._panel_upo)
        # Przyciski podglądu UPO tuż pod panelem plików UPO: czytają ostatnią
        # wysyłkę za okres z bazy (albo plik wskazany przez użytkownika) i
        # niczego nie wysyłają.
        pasek_upo = QHBoxLayout()
        pasek_upo.addWidget(self._przycisk_podglad_upo)
        pasek_upo.addWidget(self._przycisk_podglad_upo_plik)
        pasek_upo.addStretch()
        uklad_grupy_okres.addLayout(pasek_upo)
        # Eksport rejestru za rok (plik roczny), nie za okres: ta sama funkcja co `rejestr-vat eksportuj-*`.
        self._selektor_rok_rejestrow = QSpinBox()
        self._selektor_rok_rejestrow.setRange(dolna_granica_roku(int(self._okres_miesiaca[:4]), self._cfg.data_rozpoczecia.year), 2100)
        self._selektor_rok_rejestrow.setValue(int(self._okres_miesiaca[:4]))
        self._przycisk_eksport_sprzedaz = QPushButton("Eksportuj rejestr sprzedaży")
        self._przycisk_eksport_sprzedaz.clicked.connect(lambda: self._eksportuj_rejestr("sprzedaz"))
        self._przycisk_eksport_zakup = QPushButton("Eksportuj rejestr zakupu")
        self._przycisk_eksport_zakup.clicked.connect(lambda: self._eksportuj_rejestr("zakup"))
        pasek_eksportu_rejestrow = QHBoxLayout()
        pasek_eksportu_rejestrow.addWidget(QLabel("Rok rejestru:"))
        pasek_eksportu_rejestrow.addWidget(self._selektor_rok_rejestrow)
        pasek_eksportu_rejestrow.addWidget(self._przycisk_eksport_sprzedaz)
        pasek_eksportu_rejestrow.addWidget(self._przycisk_eksport_zakup)
        pasek_eksportu_rejestrow.addStretch()
        uklad_grupy_okres.addLayout(pasek_eksportu_rejestrow)
        self._panel_rejestrow = PanelPlikowSerwera(watek, self, nazwa_rodzaju="rejestr VAT")
        self._panel_rejestrow.setObjectName("vat_jpk_rejestry_eksport_serwera")
        uklad_grupy_okres.addWidget(self._panel_rejestrow)
        uklad_grupy_okres.addWidget(QLabel("Rejestr sprzedaży:"))
        uklad_grupy_okres.addWidget(self._tabela_sprzedaz)
        uklad_grupy_okres.addWidget(QLabel("Rejestr zakupu:"))
        uklad_grupy_okres.addWidget(self._tabela_zakup)
        uklad.addWidget(self._grupa_okres)

        # --- zakupy sprzed utraty zwolnienia (art. 91 ust. 7d) ---
        self._rok_zakupow: int | None = None
        self._tabela_zakupow = QTableWidget(0, 4)
        self._tabela_zakupow.setHorizontalHeaderLabels(["Dowód", "Okres", "Wpływ", "Decyzja"])
        self._tabela_zakupow.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._tabela_zakupow.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._przycisk_zwiazek = QPushButton("Związany ze sprzedażą opodatkowaną")
        self._przycisk_zwiazek.clicked.connect(self._ustaw_zwiazek)
        self._przycisk_cofnij_zwiazek = QPushButton("Cofnij decyzję")
        self._przycisk_cofnij_zwiazek.clicked.connect(self._cofnij_zwiazek)
        pasek_zakupow = QHBoxLayout()
        pasek_zakupow.addWidget(self._przycisk_zwiazek)
        pasek_zakupow.addWidget(self._przycisk_cofnij_zwiazek)
        pasek_zakupow.addStretch()
        self._grupa_zakupow = QGroupBox("Zakupy sprzed utraty zwolnienia (art. 91 ust. 7d)")
        uklad_zakupow = QVBoxLayout(self._grupa_zakupow)
        etykieta_zakupow = QLabel(
            "Zakup z wpływem przed dniem utraty nie wchodzi do P_48 w swoim okresie. "
            "Oznaczenie przenosi jego VAT do P_48 miesiąca utraty; to Twoje oświadczenie."
        )
        etykieta_zakupow.setWordWrap(True)
        uklad_zakupow.addWidget(etykieta_zakupow)
        uklad_zakupow.addWidget(self._tabela_zakupow)
        uklad_zakupow.addLayout(pasek_zakupow)
        uklad.addWidget(self._grupa_zakupow)

        # --- kurs euro małego podatnika i zerowa sprzedaż VAT ---
        # Potwierdzenie i odczyt kursu oraz zerowa sprzedaż są dla każdej formy: JPK_V7K i limit małego podatnika
        # wymagają ich także od spółki. Te same funkcje co CLI `maly-podatnik` i strona.
        self._rok_odczytu: int | None = None
        self._rok_zerowej: int = 0
        self._przycisk_kurs = QPushButton("Kurs euro małego podatnika…")
        self._przycisk_kurs_odczyt = QPushButton("Pokaż kurs euro…")
        self._przycisk_zerowa = QPushButton("Zerowa sprzedaż VAT za rok…")
        self._przycisk_zerowa_cofnij = QPushButton("Cofnij zerową sprzedaż VAT…")
        self._przyciski_kursu_i_zerowej = (
            self._przycisk_kurs,
            self._przycisk_kurs_odczyt,
            self._przycisk_zerowa,
            self._przycisk_zerowa_cofnij,
        )
        self._przycisk_kurs.clicked.connect(self._potwierdz_kurs)
        self._przycisk_kurs_odczyt.clicked.connect(self._pokaz_kurs)
        self._przycisk_zerowa.clicked.connect(self._potwierdz_zerowa_sprzedaz)
        self._przycisk_zerowa_cofnij.clicked.connect(self._cofnij_zerowa_sprzedaz)
        pasek_kursu = RzadZawijany()
        for przycisk in self._przyciski_kursu_i_zerowej:
            pasek_kursu.addWidget(przycisk)
        pasek_kursu.addStretch()
        grupa_kursu = QGroupBox("Kurs euro i zerowa sprzedaż (limit małego podatnika i JPK_V7K)")
        uklad_grupy_kursu = QVBoxLayout(grupa_kursu)
        uklad_grupy_kursu.addLayout(pasek_kursu)
        uklad.addWidget(grupa_kursu)

        # --- JPK_PKPiR za rok ---

        self._selektor_rok_pkpir = QSpinBox()
        self._selektor_rok_pkpir.setRange(dolna_granica_roku(int(self._okres_miesiaca[:4]), self._cfg.data_rozpoczecia.year), 2100)
        self._selektor_rok_pkpir.setValue(int(self._okres_miesiaca[:4]))
        self._przycisk_generuj_pkpir = QPushButton("Generuj JPK_PKPiR")
        self._etykieta_pkpir = QLabel()
        self._etykieta_pkpir.setWordWrap(True)
        self._etykieta_pkpir.setObjectName("vat_jpk_pkpir_wynik")

        pasek_pkpir = QHBoxLayout()
        pasek_pkpir.addWidget(QLabel("Rok:"))
        pasek_pkpir.addWidget(self._selektor_rok_pkpir)
        pasek_pkpir.addWidget(self._przycisk_generuj_pkpir)
        pasek_pkpir.addStretch()

        formularz_pkpir = QFormLayout()
        formularz_pkpir.addRow(pasek_pkpir)
        formularz_pkpir.addRow("Wynik:", self._etykieta_pkpir)

        grupa_pkpir = QGroupBox("JPK_PKPiR za rok (roczny)")
        uklad_grupy_pkpir = QVBoxLayout(grupa_pkpir)
        uklad_grupy_pkpir.addLayout(formularz_pkpir)
        self._panel_pkpir = PanelPlikowSerwera(watek, self, nazwa_rodzaju="JPK_PKPiR")
        self._panel_pkpir.setObjectName("vat_jpk_pkpir_serwera")
        uklad_grupy_pkpir.addWidget(self._panel_pkpir)
        uklad.addWidget(grupa_pkpir)

        # --- JPK_ST za rok ---
        # Trzeci przycisk generacji obok `generuj_v7m`/`generuj_pkpir` —
        # bez niego brak JPK_ST czyta się jako „program się nie da",
        # nie „jeszcze nie podpięte".
        # Środki bez wymaganych metadanych
        # (rodzaj składnika, data i sposób nabycia — migracja 0022) i tak
        # odrzucą generację przez `jpk.st._wymagaj_dane`; okno pokazuje to
        # jako zwykły błąd domenowy, a naprawa idzie przez „Uzupełnij
        # metadane JPK_ST…" na ekranie Środki trwałe.
        self._selektor_rok_st = QSpinBox()
        self._selektor_rok_st.setRange(dolna_granica_roku(int(self._okres_miesiaca[:4]), self._cfg.data_rozpoczecia.year), 2100)
        self._selektor_rok_st.setValue(int(self._okres_miesiaca[:4]))
        self._przycisk_generuj_st = QPushButton("Generuj JPK_ST")
        self._etykieta_st = QLabel()
        self._etykieta_st.setWordWrap(True)
        self._etykieta_st.setObjectName("vat_jpk_st_wynik")

        pasek_st = QHBoxLayout()
        pasek_st.addWidget(QLabel("Rok:"))
        pasek_st.addWidget(self._selektor_rok_st)
        pasek_st.addWidget(self._przycisk_generuj_st)
        pasek_st.addStretch()

        formularz_st = QFormLayout()
        formularz_st.addRow(pasek_st)
        formularz_st.addRow("Wynik:", self._etykieta_st)

        grupa_st = QGroupBox("JPK_ST za rok (ewidencja środków trwałych)")
        uklad_grupy_st = QVBoxLayout(grupa_st)
        uklad_grupy_st.addLayout(formularz_st)
        self._panel_st = PanelPlikowSerwera(watek, self, nazwa_rodzaju="JPK_ST")
        self._panel_st.setObjectName("vat_jpk_st_serwera")
        uklad_grupy_st.addWidget(self._panel_st)
        uklad.addWidget(grupa_st)

        self._przycisk_pokaz.clicked.connect(self._pokaz_rejestry)
        self._przycisk_generuj_v7m.clicked.connect(self._generuj_v7m)
        self._przycisk_uzgodnij.clicked.connect(self._uzgodnij)
        self._przycisk_podglad_jpk.clicked.connect(self._podglad_jpk)
        self._przycisk_podglad_jpk_plik.clicked.connect(self._podglad_jpk_z_pliku)
        self._przycisk_podglad_upo.clicked.connect(self._podglad_upo)
        self._przycisk_podglad_upo_plik.clicked.connect(self._podglad_upo_z_pliku)
        self._przycisk_wyslij.clicked.connect(self._wyslij)
        self._przycisk_generuj_pkpir.clicked.connect(self._generuj_pkpir)
        self._przycisk_generuj_st.clicked.connect(self._generuj_st)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_STATUS_VAT, self._blad)
        router.zarejestruj(_POL_REJESTRY, self._blad)
        router.zarejestruj(_POL_ZAKUPY, self._blad)
        router.zarejestruj(_POL_ZWIAZEK, self._blad)
        router.zarejestruj(_POL_GENERUJ_V7M, self._blad)
        router.zarejestruj(_POL_UZGODNIJ, self._blad)
        router.zarejestruj(_POL_PODGLAD_JPK, self._blad)
        router.zarejestruj(_POL_PODGLAD_JPK_PLIK, self._blad)
        router.zarejestruj(_POL_PODGLAD_ZAPISU, self._blad)
        router.zarejestruj(_POL_PODGLAD_UPO, self._blad)
        router.zarejestruj(_POL_PODGLAD_UPO_PLIK, self._blad)
        router.zarejestruj(_POL_WYSLIJ, self._blad)
        router.zarejestruj(_POL_STAN_PROB, self._blad_stanu_prob)
        router.zarejestruj(_POL_GENERUJ_PKPIR, self._blad)
        router.zarejestruj(_POL_GENERUJ_ST, self._blad)
        router.zarejestruj(_POL_EKSPORT_REJESTRU, self._blad)
        for id_kursu in (_POL_KURS, _POL_KURS_ODCZYT, _POL_ZEROWA, _POL_ZEROWA_COFNIJ):
            router.zarejestruj(id_kursu, self._blad_kursu_i_zerowej)

        # Dopiero TERAZ, po podłączeniu `wynik_gotowy`/routera błędów —
        # zlecenie wysłane wcześniej (jak przy pierwszym podejściu do
        #) wygrywało czasem wyścig z wątkiem roboczym: zapytanie o
        # status VAT jest tanie (jedno zapytanie SQL, żadnego I/O na
        # sieć), więc odpowiedź potrafiła wrócić i wyemitować się w
        # próżnię, ZANIM `self._watek.wynik_gotowy.connect` wyżej
        # zdążyło się wykonać — sygnał bez podłączonego slotu ginie, nie
        # czeka na późniejsze podłączenie. Zmierzone bezpośrednio na tym
        # stosie (manualna pętla `QApplication.processEvents` plus
        # pytest — oba pokazywały identyczny objaw: baner trwale
        # utknięty na „Sprawdzanie statusu VAT…").
        # Metoda JPK nie jest znana, dopóki „Pokaż rejestry” jej nie pobierze: przyciski JPK startują wyłączone,
        # a zmiana okresu wyłącza je ponownie (metoda była dla innego miesiąca).
        self._ustaw_metode(_METODA_NIESPRAWDZONA)
        self._pole_okres.textChanged.connect(self._okres_zmieniony)
        self._zapytaj_o_status_vat()
        self._zapytaj_o_prog_uzasadnienia()

    def ustaw_okres(self, okres: str) -> None:
        """Miesiąc z nagłówka okna. Zapisuje go i zaznacza ekran do odświeżenia;
        odczyt robi `odswiez`, który okno woła na widocznym ekranie.

        Zmieniony miesiąc zrzuca wynik poprzedniego: rejestry, sumy, wygenerowane pliki i panele,
        żeby pod nowym miesiącem nie zostały kwoty albo UPO starego."""
        if okres != self._okres_miesiaca:
            self._zrzuc_wynik_okresu()
        self._okres_miesiaca = okres
        self._pole_okres.blockSignals(True)
        self._pole_okres.setText(okres)
        self._pole_okres.blockSignals(False)
        self._okres_zmieniony(okres)
        for selektor in (self._selektor_rok_rejestrow, self._selektor_rok_pkpir, self._selektor_rok_st):
            selektor.setValue(int(okres[:4]))

    def odswiez(self) -> None:
        """Dane za miesiąc z nagłówka: to samo co przycisk „Pokaż rejestry”, gdy jest okres."""
        if self._pole_okres.text().strip():
            self._pokaz_rejestry()

    def _zrzuc_wynik_okresu(self) -> None:
        """Rejestry, sumy, wygenerowane pliki i panele wyniku poprzedniego okresu. Używane przy zmianie
        miesiąca i przy błędzie odczytu rejestrów, żeby nie zostały kwoty ani UPO starego okresu."""
        self._dane_okresu = None
        self._etykieta_sumy.setText("")
        self._tabela_zakupow.setRowCount(0)
        self._ostatni_wynik_v7m = None
        self._ostatni_wynik_v7k = None
        self._panel_v7m.wyczysc()
        self._panel_upo.wyczysc()

    @staticmethod
    def _dopasuj_naglowki(tabela: QTableView, liczba_kolumn: int) -> None:
        # Wygląd wspólny dla wszystkich tabel programu (wiersz 44 px,
        # wyraźny nagłówek, zaznaczenie całego wiersza) — patrz
        # `gui.powloka.zastosuj_wyglad_tabeli`. Wołane PRZED pętlą niżej,
        # bo ta pętla nadpisuje tryb rozciągania POJEDYNCZYCH kolumn nad
        # wspólnym ustawieniem `Interactive` na całym nagłówku.
        zastosuj_wyglad_tabeli(tabela)
        naglowek = tabela.horizontalHeader()
        for kolumna in range(liczba_kolumn):
            naglowek.setSectionResizeMode(
                kolumna,
                QHeaderView.ResizeMode.Stretch
                if kolumna == _KOLUMNA_ROZCIAGANA
                else QHeaderView.ResizeMode.ResizeToContents,
            )

    def _zapytaj_o_status_vat(self) -> None:
        self._kontekst.wyslij(
            self._watek, _POL_STATUS_VAT, polecenia.pobierz_status_vat_biezacy
        )

    def _zapytaj_o_prog_uzasadnienia(self) -> None:
        self._kontekst.wyslij(
            self._watek, _POL_PROG_KOREKTY, polecenia.pobierz_prog_uzasadnienia_korekty
        )

    def _pokaz_prog_uzasadnienia(self, prog):
        """Napis pola niesie próg z usługi, nie stałą z okna; kwota w formacie okna."""
        self._pole_uzasadnienia.setPlaceholderText(
            f"Uzasadnienie korekty (tylko przy nadpłacie ponad {formatuj_kwote(prog)} zł)"
        )

    def _ustaw_status_vat(self, status: str) -> None:
        self._status_vat = status
        self._przelicz_etykieta_status()

    def _przelicz_etykieta_status(self) -> None:
        """Jedyne miejsce składające etykietę statusu VAT: podstawowy stan
        z profilu PLUS dodatek metody (`_NIESPRAWDZONA_HTML`, `_BRAK_METODY_HTML`,
        `_NIE_DOTYCZY_HTML` albo `_WYKLUCZENIA_HTML`). Dwie składowe, bo status i metoda wracają
        osobnymi zleceniami wątku — każde bezpośrednie `setText` nadpisałoby
        dodatek tej drugiej."""
        if self._status_vat is None:
            tekst = "Sprawdzanie statusu VAT…"
        elif self._status_vat == "czynny":
            tekst = "Firma jest zarejestrowana jako czynny podatnik VAT."
        elif self._status_vat == "zwolniony":
            tekst = (
                "<b>Firma korzysta ze zwolnienia podmiotowego z VAT</b> — VAT nie "
                "jest naliczany. Rejestry poniżej są puste dlatego, że VAT nie jest "
                "naliczany — nie dlatego, że nie było sprzedaży."
            )
        elif self._status_vat == "utrata":
            tekst = (
                "<b>Zwolnienie z VAT straciło moc</b> od dnia przekroczenia limitu, a VAT-R "
                "nie była zgłoszona przed tym dniem (art. 96 ust. 5 pkt 2). Od tego dnia "
                "obowiązuje VAT. Szczegóły są w Skrzynce pracy."
            )
        elif self._status_vat == "nieustalony" and prowadzi_ksiegi_handlowe(self._cfg):
            tekst = podatki_profil.TEKST_STATUS_NIEUSTALONY_SPOLKI
        elif self._status_vat == "nieustalony":
            tekst = podatki_profil.TEKST_STATUS_NIEUSTALONY_FIRMY
        else:
            tekst = (
                "<b>Firma NIE jest zarejestrowana jako czynny podatnik VAT</b>. Rejestry "
                "poniżej są puste dlatego, że VAT nie jest naliczany — nie dlatego, "
                "że nie było sprzedaży."
            )
        self._etykieta_status_vat.setText(tekst + self._dodatek_metody)

    # --- okres: rejestry / generacja / uzgodnienie / wysyłka ---

    def _okres(self) -> str | None:
        okres = self._pole_okres.text().strip()
        if not okres:
            QMessageBox.warning(self, "Brak danych", "Podaj okres (RRRR-MM).")
            return None
        return okres

    def _pokaz_rejestry(self) -> None:
        okres = self._okres()
        if okres is None:
            return
        self._kontekst.wyslij(
            self._watek, _POL_REJESTRY, polecenia.pobierz_dane_okresu_jpk, okres
        )
        self._rok_zakupow = int(okres[:4])
        self._odswiez_zakupy()
        # Metoda (kwartalna albo miesięczna) rozstrzyga, którego JPK dotyczy
        # ten miesiąc — czytana ZAWSZE razem z rejestrami, żeby przyciski
        # i wysyłka nie mogły być opisane innym rodzajem pliku niż ten, który
        # faktycznie powstanie.
        self._okres_metody = okres
        self._kontekst.wyslij(
            self._watek, _POL_METODA, polecenia.stan_metody_jpk, okres
        )
        self._zapytaj_o_stan_prob()

    def _okres_zmieniony(self, _tekst: str) -> None:
        """Metoda dotyczy okresu, który był pokazany: zmiana pola okresu wyłącza przyciski JPK,
        aż „Pokaż rejestry” pobierze metodę dla nowego okresu. Zwrot nadwyżki i uzasadnienie korekty też
        dotyczą jednego okresu, więc wracają do pustych: inaczej przeszłyby do pliku za inny miesiąc (C098#7)."""
        self._ustaw_metode(_METODA_NIESPRAWDZONA)
        self._wybor_zwrotu.setCurrentIndex(0)
        self._pole_uzasadnienia.clear()
        # Nadwyżka z P_39 też dotyczy jednego miesiąca: kwota z poprzedniego zapisywałaby się jako P_39 za nowy.
        self._pole_nadwyzki.clear()

    def _ustaw_metode(self, stan: str | None) -> None:
        """Jedno miejsce opisujące ekran metodą podatnika: przyciski, tooltip
        wysyłki i tytuł grupy mówią zawsze o tym rodzaju pliku, który
        rzeczywiście powstanie (JPK_V7M albo kwartalny JPK_V7K, art. 99
        ust. 2 i 3 ustawy o VAT). TRI-STAN `podatki.profil.jpk_kwartalny`:
        `None` = metody NIE WOLNO wybrać — przyciski generacji, podglądu i
        wysyłki JPK są nieczynne, a etykieta mówi, co uzupełnić (reguła
        twarda 5: brak profilu obejmującego okres to odmowa wyboru
        formularza, nie ciche założenie miesięczne). `_METODA_NIESPRAWDZONA`
        też wyłącza przyciski, ale mówi tylko, że metody jeszcze nie
        odczytano. Przy kwartalnej
        etykieta niesie też zdanie o wyłączeniach z metody (art. 99
        ust. 3a-3e), których program nie ma jak sprawdzić."""
        kwartalna = {"kwartalna": True, "miesieczna": False}.get(stan or "")
        self._kwartalna = kwartalna
        if kwartalna is not True:
            self._ostatni_wynik_v7k = None
        if kwartalna is None:
            nie_dotyczy = stan == "nie_dotyczy"
            if nie_dotyczy:
                powod = "Wyłączony: VAT za ten okres nie dotyczy podatnika."
                spolka = prowadzi_ksiegi_handlowe(self._cfg)
                self._dodatek_metody = _NIE_DOTYCZY_SPOLKI_HTML if spolka else _NIE_DOTYCZY_HTML
                tytul = "Rejestry VAT za okres (VAT nie dotyczy)"
            elif stan == _METODA_NIESPRAWDZONA:
                powod = "Wyłączony: najpierw kliknij „Pokaż rejestry” dla wybranego okresu."
                self._dodatek_metody = _NIESPRAWDZONA_HTML
                tytul = "Rejestry VAT za okres"
            else:
                spolka = prowadzi_ksiegi_handlowe(self._cfg)
                zrodlo = "kartoteka statusu VAT spółki" if spolka else "profil podatkowy"
                powod = f"Wyłączony, dopóki {zrodlo} nie rozstrzygnie metody JPK za wybrany okres."
                self._dodatek_metody = _BRAK_METODY_SPOLKI_HTML if spolka else _BRAK_METODY_HTML
                tytul = "Rejestry VAT za okres (metoda JPK nieznana)"
            self._przycisk_generuj_v7m.setText("Generuj JPK")
            self._przycisk_podglad_jpk.setText("Podgląd JPK")
            self._przycisk_generuj_v7m.setEnabled(False)
            self._przycisk_podglad_jpk.setEnabled(False)
            self._przycisk_wyslij.setEnabled(False)
            self._przycisk_generuj_v7m.setToolTip(powod)
            self._przycisk_wyslij.setToolTip(powod)
            self._grupa_okres.setTitle(tytul)
        else:
            rodzaj = "JPK_V7K" if kwartalna else "JPK_V7M"
            self._dodatek_metody = _WYKLUCZENIA_HTML if kwartalna else ""
            self._przycisk_generuj_v7m.setText(f"Generuj {rodzaj}")
            self._przycisk_podglad_jpk.setText(f"Podgląd {rodzaj}")
            self._przycisk_generuj_v7m.setEnabled(True)
            self._przycisk_podglad_jpk.setEnabled(True)
            self._przycisk_generuj_v7m.setToolTip("")
            self._przycisk_wyslij.setToolTip(
                f"Wymaga najpierw wygenerowania {rodzaj} dla tego samego okresu."
            )
            self._grupa_okres.setTitle(f"Rejestry VAT i {rodzaj} za okres")
        self._przelicz_etykieta_status()
        self._odswiez_sumy()

    def _uniewaznij_wygenerowany(self) -> None:
        """Decyzja o zakupie zmienia ewidencję, więc wygenerowany plik i jego kwoty są nieaktualne. Wysyłka
        wraca dopiero po nowej generacji (C098#5)."""
        self._ostatni_wynik_v7m = None
        self._ostatni_wynik_v7k = None
        self._panel_v7m.wyczysc()
        self._przycisk_wyslij.setEnabled(False)
        self._przycisk_wyslij.setToolTip(
            "Decyzja o zakupie zmieniła ewidencję: wygeneruj JPK ponownie przed wysyłką."
        )

    def _generuj_v7m(self) -> None:
        okres = self._okres()
        if okres is None:
            return
        if self._kwartalna is None:
            QMessageBox.warning(
                self,
                "Metoda JPK nieznana",
                _brak_metody_okno(self._cfg),
            )
            return
        self._przycisk_generuj_v7m.setEnabled(False)
        # Najpierw podgląd: kwoty i skrót pliku. Wyślij zostaje, jak było, dopóki podgląd nie zostanie zapisany. Zapis rusza dopiero po „Zapisz plik” w oknie podglądu.
        funkcja = polecenia.podglad_przed_jpk_v7k if self._kwartalna else polecenia.podglad_przed_jpk_v7m
        self._kontekst.wyslij(
            self._watek,
            _POL_PODGLAD_ZAPISU,
            funkcja,
            okres,
            zwrot_termin=self._wybor_zwrotu.currentData(),
            opis=f"Podgląd JPK za okres {okres} przed zapisem",
            uzasadnienie=self._pole_uzasadnienia.text().strip() or None,
        )

    def _zapisz_z_podgladu(self, podglad: PodgladV7) -> None:
        """Zapis dokładnie tego pliku, który pokazał podgląd: data wytworzenia i SHA-256 idą do usługi, która
        odmówi, gdy dane zmieniły się od podglądu."""
        self._przycisk_generuj_v7m.setEnabled(False)
        self._wyslij_przed_zapisem = self._przycisk_wyslij.isEnabled()
        self._przycisk_wyslij.setEnabled(False)
        funkcja = polecenia.generuj_jpk_v7k if podglad.rodzaj == "JPK_V7K" else polecenia.generuj_jpk_v7m
        self._kontekst.wyslij(
            self._watek,
            _POL_GENERUJ_V7M,
            funkcja,
            podglad.okres,
            zwrot_termin=podglad.zwrot_termin,
            uzasadnienie=podglad.uzasadnienie,
            data_wytworzenia=podglad.data_wytworzenia,
            oczekiwany_sha256=podglad.sha256,
            opis=f"Zapis {podglad.rodzaj} za okres {podglad.okres} z podglądu",
        )

    def _odswiez_zakupy(self) -> None:
        if self._rok_zakupow is None:
            return
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAKUPY,
            polecenia.pobierz_zakupy_przed_utrata,
            self._rok_zakupow,
        )

    def _pokaz_zakupy(self, zakupy: tuple) -> None:
        self._tabela_zakupow.setRowCount(len(zakupy))
        for wiersz, z in enumerate(zakupy):
            decyzja = (
                f"z dnia {z.data_decyzji.isoformat()}"
                if z.data_decyzji is not None
                else "bez decyzji"
            )
            for kolumna, tekst in enumerate((z.dowod, z.okres, z.dzien_tekst, decyzja)):
                pozycja = QTableWidgetItem(tekst)
                if kolumna == 0:
                    pozycja.setData(Qt.ItemDataRole.UserRole, z.faktura_zakupu_id)
                self._tabela_zakupow.setItem(wiersz, kolumna, pozycja)

    def _zaznaczony_zakup_id(self) -> int | None:
        zaznaczone = self._tabela_zakupow.selectionModel().selectedRows()
        if not zaznaczone:
            QMessageBox.warning(self, "Brak zaznaczenia", "Zaznacz zakup w tabeli.")
            return None
        pozycja = self._tabela_zakupow.item(zaznaczone[0].row(), 0)
        if pozycja is None:
            return None
        return int(pozycja.data(Qt.ItemDataRole.UserRole))

    def _ustaw_zwiazek(self) -> None:
        id_zakupu = self._zaznaczony_zakup_id()
        if id_zakupu is None:
            return
        self._kontekst.wyslij(
            self._watek,
            _POL_ZWIAZEK,
            polecenia.ustaw_zwiazek_zakupu,
            id_zakupu,
            opis=f"Decyzja: zakup {id_zakupu} związany ze sprzedażą opodatkowaną",
        )

    def _cofnij_zwiazek(self) -> None:
        id_zakupu = self._zaznaczony_zakup_id()
        if id_zakupu is None:
            return
        self._kontekst.wyslij(
            self._watek,
            _POL_ZWIAZEK,
            polecenia.cofnij_zwiazek_zakupu,
            id_zakupu,
            opis=f"Cofnięcie decyzji o zakupie {id_zakupu}",
        )

    def _uzgodnij(self) -> None:
        okres = self._okres()
        if okres is None:
            return
        self._przycisk_uzgodnij.setEnabled(False)
        self._kontekst.wyslij(
            self._watek, _POL_UZGODNIJ, polecenia.uzgodnij_kpir_jpk, okres
        )

    def _podglad_jpk(self) -> None:
        """Podgląd JPK_V7M albo JPK_V7K wygenerowanego za okres: ścieżkę
        pliku bierze wiersz `jpk_v7m_deklaracja`/`jpk_v7k_deklaracja`, nie
        dysk użytkownika (ta sama droga
        działa w trybie zdalnym, gdzie serwer nie widzi lokalnych plików)."""
        okres = self._okres()
        if okres is None:
            return
        if self._kwartalna is None:
            QMessageBox.warning(
                self,
                "Metoda JPK nieznana",
                _brak_metody_okno(self._cfg),
            )
            return
        self._przycisk_podglad_jpk.setEnabled(False)
        if self._kwartalna:
            self._rodzaj_zlecenia = "JPK_V7K"
            self._kontekst.wyslij(
                self._watek,
                _POL_PODGLAD_JPK,
                polecenia.podglad_jpk_v7k_wygenerowanego,
                okres,
            )
            return
        self._rodzaj_zlecenia = "JPK_V7M"
        self._kontekst.wyslij(
            self._watek, _POL_PODGLAD_JPK, polecenia.podglad_jpk_wygenerowanego, okres
        )

    def _podglad_jpk_z_pliku(self) -> None:
        """Podgląd pliku wskazanego przez użytkownika. Okno czyta plik po
        swojej stronie i przesyła bajty: w trybie zdalnym serwer nie ma
        dostępu do lokalnego dysku, w trybie lokalnym działa identycznie."""
        sciezka, _ = QFileDialog.getOpenFileName(
            self, "Wybierz plik JPK", "", "Pliki XML (*.xml)"
        )
        if not sciezka:
            return
        try:
            bajty = Path(sciezka).read_bytes()
        except OSError as blad:
            QMessageBox.warning(self, "Nie da się odczytać pliku", str(blad))
            return
        self._przycisk_podglad_jpk_plik.setEnabled(False)
        # Plik z dysku nie mówi, czy to V7M czy V7K: tytuł podglądu jest ogólny,
        # a nie echem ostatnio wygenerowanego zlecenia.
        self._rodzaj_zlecenia = "JPK"
        self._kontekst.wyslij(
            self._watek,
            _POL_PODGLAD_JPK_PLIK,
            polecenia.podglad_jpk_z_bajtow,
            Path(sciezka).name,
            bajty,
        )

    def _podglad_upo(self) -> None:
        okres = self._okres()
        if okres is None:
            return
        self._przycisk_podglad_upo.setEnabled(False)
        self._kontekst.wyslij(
            self._watek, _POL_PODGLAD_UPO, polecenia.podglad_upo_wysylki, okres
        )

    def _podglad_upo_z_pliku(self) -> None:
        sciezka, _ = QFileDialog.getOpenFileName(
            self, "Wybierz plik UPO", "", "Pliki XML (*.xml)"
        )
        if not sciezka:
            return
        try:
            bajty = Path(sciezka).read_bytes()
        except OSError as blad:
            QMessageBox.warning(self, "Nie da się odczytać pliku", str(blad))
            return
        self._przycisk_podglad_upo_plik.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_PODGLAD_UPO_PLIK,
            polecenia.podglad_upo_z_bajtow,
            Path(sciezka).name,
            bajty,
        )

    def _brak_wygenerowanego_pliku(self, rodzaj: str) -> None:
        """Klik „Wyślij” bez pliku dla bieżącej metody mówi, czego brakuje.
        Przycisk zostaje aktywny po zmianie okresu, więc cicha odmowa byłaby
        myląca: użytkownik nie wie, dlaczego nic się nie dzieje."""
        QMessageBox.warning(
            self,
            "Brak wygenerowanego pliku",
            f"Za ten okres nie ma wygenerowanego {rodzaj}. Najpierw wygeneruj go "
            "przyciskiem „Generuj …” na tym ekranie.",
        )

    def _wyslij(self) -> None:
        if self._kwartalna is None:
            QMessageBox.warning(
                self,
                "Metoda JPK nieznana",
                _brak_metody_okno(self._cfg),
            )
            return
        if self._kwartalna:
            if self._ostatni_wynik_v7k is None:
                self._brak_wygenerowanego_pliku("JPK_V7K")
                return
            # Deklaracja kwartalna: dialog pokazuje kwoty CAŁEGO kwartału
            # (kwartal_dane) — ale TYLKO dla pliku za miesiąc 3 kwartału.
            # Plik za miesiące 1 i 2 kwartału NIE MA deklaracji (art. 99
            # ust. 2 ustawy o VAT), więc potwierdzenie mówi o tym zdaniem,
            # a nie kwotami, których w tym pliku nie ma.
            okres = self._ostatni_wynik_v7k.okres
            srodowisko = srodowisko_wysylki_jpk(self._cfg)
            # Skrót bajtów, które pokazuje potwierdzenie, idzie do wysyłki: inny plik na dysku to odmowa.
            skrot = hashlib.sha256(self._ostatni_wynik_v7k.xml_bytes).hexdigest()
            dialog = PotwierdzenieWysylkiJPKDialog(
                okres,
                self._ostatni_wynik_v7k.dane.kwartal_dane,
                srodowisko,
                parent=self,
                forma_prawna=self._cfg.forma_prawna,
                rodzaj="JPK_V7K",
                z_deklaracja=self._ostatni_wynik_v7k.dane.z_deklaracja,
                skrot=skrot,
            )
            if dialog.exec() != PotwierdzenieWysylkiJPKDialog.DialogCode.Accepted:
                return
            self._przycisk_wyslij.setEnabled(False)
            self._rodzaj_zlecenia = "JPK_V7K"
            self._zlecona_wysylka = (okres, "JPK_V7K")
            self._kontekst.wyslij(
                self._watek,
                _POL_WYSLIJ,
                potwierdzone_w_dialogu(self._watek, polecenia.wyslij_jpk_v7k),
                okres,
                opis=f"Wysyłka JPK_V7K za okres {okres} do bramki Ministerstwa Finansów",
                srodowisko=srodowisko,
                tryb_autoryzacji=dialog.tryb_autoryzacji(),
                client=self._http_klient_testowy,
                oczekiwany_sha256=skrot,
            )
            return
        if self._ostatni_wynik_v7m is None:
            self._brak_wygenerowanego_pliku("JPK_V7M")
            return
        okres = self._ostatni_wynik_v7m.okres
        srodowisko = srodowisko_wysylki_jpk(self._cfg)
        # Skrót bajtów, które pokazuje potwierdzenie, idzie do wysyłki: inny plik na dysku to odmowa.
        skrot = hashlib.sha256(self._ostatni_wynik_v7m.xml_bytes).hexdigest()
        dialog = PotwierdzenieWysylkiJPKDialog(
            okres,
            self._ostatni_wynik_v7m.dane,
            srodowisko,
            parent=self,
            forma_prawna=self._cfg.forma_prawna,
            rodzaj="JPK_V7M",
            skrot=skrot,
        )
        if dialog.exec() != PotwierdzenieWysylkiJPKDialog.DialogCode.Accepted:
            return
        self._przycisk_wyslij.setEnabled(False)
        self._rodzaj_zlecenia = "JPK_V7M"
        self._zlecona_wysylka = (okres, "JPK_V7M")
        self._kontekst.wyslij(
            self._watek,
            _POL_WYSLIJ,
            potwierdzone_w_dialogu(self._watek, polecenia.wyslij_jpk_v7m),
            okres,
            opis=f"Wysyłka JPK_V7M za okres {okres} do bramki Ministerstwa Finansów",
            srodowisko=srodowisko,
            tryb_autoryzacji=dialog.tryb_autoryzacji(),
            client=self._http_klient_testowy,
            oczekiwany_sha256=skrot,
        )

    def _eksportuj_rejestr(self, rodzaj: str) -> None:
        rok = self._selektor_rok_rejestrow.value()
        self._kontekst.wyslij(
            self._watek,
            _POL_EKSPORT_REJESTRU,
            polecenia.eksportuj_rejestr_vat,
            rodzaj=rodzaj,
            rok=rok,
            opis=f"Eksport rejestru VAT {rodzaj} za {rok}",
        )

    def _generuj_pkpir(self) -> None:
        rok = self._selektor_rok_pkpir.value()
        self._przycisk_generuj_pkpir.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_GENERUJ_PKPIR,
            polecenia.generuj_jpk_pkpir,
            rok,
            opis=f"Wygenerowanie JPK_PKPiR za rok {rok}",
        )

    def _generuj_st(self) -> None:
        rok = self._selektor_rok_st.value()
        self._przycisk_generuj_st.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_GENERUJ_ST,
            polecenia.generuj_jpk_st,
            rok,
            opis=f"Wygenerowanie JPK_ST za rok {rok}",
        )

    # --- reakcja na zmianę podmiotu ---

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        """Ten ekran, jako jedyny, NIE jest odświeżany przez
        `OknoGlowne._odswiez_dane` po przełączeniu podmiotu (patrz
        `okno_glowne.py`) — to jest jedyne miejsce, które czyści go po
        przełączeniu. Bez tego rejestry, sumy i wynik JPK_PKPiR
        poprzedniego podmiotu zostawałyby na ekranie opisanym już nazwą
        nowego. Stan doprowadzony do tego samego, co zaraz po zbudowaniu
        ekranu (`__init__`).

        Przyciski generujące/odczytujące są tu WŁĄCZANE, a nie tylko
        czyszczone dane — patrz `_ustaw_przyciski_generowania`. Każdy
        z nich wyłącza się na czas liczenia i wraca do życia dopiero w
        `_wynik_gotowy` — a `_wynik_gotowy` odrzuca zaległą odpowiedź
        (`przyjmij`) ZANIM dojdzie do linii włączającej. Bez tego
        przywrócenia użytkownik, który przełączył podmiot w trakcie
        liczenia, dostawał trwale martwy przycisk i ZERO komunikatu: ani
        wyniku, ani błędu, ani zmiany stanu. Na ekranie generującym pliki
        dla urzędu skarbowego cisza jest gorsza niż błąd — użytkownik
        może uznać, że JPK powstał (pomiar: `tests/test_verify_v4_sygnal.py`)."""
        self._model_sprzedaz.ustaw_wiersze(())
        self._model_zakup.ustaw_wiersze(())
        self._etykieta_sumy.setText("")
        self._wyczysc_stan_wysylki()
        self._ostatni_wynik_v7m = None
        self._ostatni_wynik_v7k = None
        self._przycisk_wyslij.setEnabled(False)
        self._dane_okresu = None
        self._zlecona_wysylka = None
        # Stan resetu: metoda i status nieznane, dopóki nie wrócą odpowiedzi —
        # `_ustaw_metode(_METODA_NIESPRAWDZONA)` wyłącza przyciski JPK PO
        # `_ustaw_przyciski_generowania` (bo ta włącza wszystkie), a
        # `_przelicz_etykieta_status` składa etykietę z pól, nie tekstów.
        self._ustaw_przyciski_generowania()
        # Kurs i zerowa sprzedaż są od firmy, nie od metody: zaległa odpowiedź z poprzedniej firmy jest odrzucana,
        # więc przyciski wrócić muszą tutaj, a nie w `_ustaw_przyciski_generowania`, które woła się też w trakcie zlecenia.
        self._ustaw_zajetosc_kursu(False)
        self._status_vat = None
        self._dodatek_metody = ""
        self._okres_stanu = None
        self._okres_zapytania_stanu = None
        self._otwarte_rodzaje = ()
        self._wyczysc_stan_wysylki()
        self._ustaw_metode(_METODA_NIESPRAWDZONA)
        self._etykieta_pkpir.setText("")
        for panel in (self._panel_v7m, self._panel_upo, self._panel_pkpir, self._panel_st):
            panel.wyczysc()
        self._zapytaj_o_status_vat()
        self._panel_vat_spolki.odswiez()

    def _ustaw_przyciski_generowania(self) -> None:
        """Jedyne miejsce, które wylicza dostępność czterech przycisków
        odczytu/generowania w stanie „nic nie liczy się w tle" —
        `_przycisk_wyslij` NIE jest tu, bo jego dostępność zależy od
        czegoś więcej niż braku pracy w locie (patrz `_podmiot_zmieniony`
        wyżej).

        Wprowadzone przy:
        `_przycisk_generuj_st` był POMINIĘTY we wcześniejszej łacie
        (#9649aa5) właśnie dlatego, że te przywrócenia były przepisane
        osobno w trzech miejscach — `_podmiot_zmieniony` miał tu trzy
        odrębne linie `setEnabled(True)`, o czwartej ktoś zapomniał, kiedy
        dodał czwarty przycisk. Jedno źródło prawdy zamiast listy, którą
        trzeba pamiętać rozszerzać przy każdym nowym przycisku tego
        rodzaju."""
        # Generuj i Podgląd JPK zależą od metody podatnika. Dopóki profil jej nie rozstrzygnął (`_kwartalna is None`),
        # są wyłączone, tak jak ustawia je `_ustaw_metode`. Odświeżenie innych przycisków ich nie włącza.
        metoda_znana = self._kwartalna is not None
        self._przycisk_generuj_v7m.setEnabled(metoda_znana)
        self._przycisk_uzgodnij.setEnabled(True)
        self._przycisk_podglad_jpk.setEnabled(metoda_znana)
        self._przycisk_podglad_jpk_plik.setEnabled(True)
        self._przycisk_podglad_upo.setEnabled(True)
        self._przycisk_podglad_upo_plik.setEnabled(True)
        self._przycisk_generuj_pkpir.setEnabled(True)
        self._przycisk_generuj_st.setEnabled(True)

    # --- wyniki / błędy ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        # Zapadka na zaległe odpowiedzi — pierwsza instrukcja metody,
        # przed jakimkolwiek wpisem na ekran (patrz `kontekst_powloki.py`).
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_STATUS_VAT:
            if not isinstance(wynik, str):
                return
            self._ustaw_status_vat(wynik)
        elif id_polecenia == _POL_PROG_KOREKTY:
            self._pokaz_prog_uzasadnienia(wynik)
        elif id_polecenia == _POL_REJESTRY:
            if not isinstance(wynik, DaneOkresuJPK):
                return
            self._pokaz_dane_okresu(wynik)
        elif id_polecenia == _POL_ZAKUPY:
            if isinstance(wynik, tuple):
                self._pokaz_zakupy(wynik)
        elif id_polecenia == _POL_ZWIAZEK:
            # Decyzja zmienia ewidencję: wygenerowany plik i kwoty na ekranie są już nieaktualne (C098#5).
            self._uniewaznij_wygenerowany()
            self._odswiez_zakupy()
            if self._okres_metody is not None:
                self._kontekst.wyslij(
                    self._watek, _POL_REJESTRY, polecenia.pobierz_dane_okresu_jpk, self._okres_metody
                )
        elif id_polecenia == _POL_METODA:
            if wynik is not None and not isinstance(wynik, str):
                return
            if self._okres_metody != self._pole_okres.text().strip():
                return
            self._ustaw_metode(wynik)
        elif id_polecenia == _POL_GENERUJ_V7M:
            self._przycisk_generuj_v7m.setEnabled(True)
            # Wisząca próba blokuje wysyłkę także po nowej generacji, więc stan czytamy ponownie.
            self._zapytaj_o_stan_prob()
            if isinstance(wynik, WynikGeneracjiV7K):
                self._ostatni_wynik_v7k = wynik
                self._ostatni_wynik_v7m = None
                self._panel_v7m.ustaw_pliki([wynik.sciezka_xml])
                self._panel_upo.wyczysc()
                self._przycisk_wyslij.setEnabled(True)
                # Ostrzeżenie z generacji (art. 99 ust. 3a pkt 1 — mniej niż
                # 12 miesięcy od rejestracji czynnej) idzie DO tego okna
                # potwierdzenia, żeby było widziane przed wysyłką.
                dodatek = f"\n\n{wynik.ostrzezenie}" if wynik.ostrzezenie else ""
                dodatek += _tekst_uwag(wynik.dane.uwagi_pliku)
                if wynik.z_deklaracja:
                    # Deklaracja (ostatni miesiąc kwartału): kwoty kwartału.
                    kwoty = wynik.dane.kwartal_dane
                    QMessageBox.information(
                        self,
                        "JPK_V7K wygenerowany",
                        f"Zapisano: {self._opis_pliku(wynik.sciezka_xml)}\nKwartał {wynik.kwartal}, "
                        f"deklaracja za cały kwartał.\nP_38 (należny): "
                        f"{formatuj_kwote(kwoty.p_38_podatek_nalezny)} zł\nP_48 (naliczony): "
                        f"{formatuj_kwote(kwoty.p_48_podatek_naliczony)} zł\nP_51 (do zapłaty): "
                        f"{formatuj_kwote(kwoty.p_51_do_zaplaty)} zł"
                        + _tekst_zwrotu(kwoty)
                        + dodatek,
                    )
                else:
                    QMessageBox.information(
                        self,
                        "JPK_V7K wygenerowany",
                        f"Zapisano: {self._opis_pliku(wynik.sciezka_xml)}\nKwartał {wynik.kwartal}, "
                        "plik z samą ewidencją miesiąca: deklaracja kwartalna pójdzie w pliku "
                        "za ostatni miesiąc kwartału (art. 99 ust. 2 ustawy o VAT)."
                        + dodatek,
                    )
                return
            if not isinstance(wynik, WynikGeneracji):
                return
            self._ostatni_wynik_v7m = wynik
            self._ostatni_wynik_v7k = None
            self._panel_v7m.ustaw_pliki([wynik.sciezka_xml])
            self._panel_upo.wyczysc()
            self._przycisk_wyslij.setEnabled(True)
            self._pokaz_dane_okresu(wynik.dane)
            QMessageBox.information(
                self,
                "JPK_V7M wygenerowany",
                f"Zapisano: {self._opis_pliku(wynik.sciezka_xml)}\nP_38 (należny): "
                f"{formatuj_kwote(wynik.dane.p_38_podatek_nalezny)} zł\nP_48 (naliczony): "
                f"{formatuj_kwote(wynik.dane.p_48_podatek_naliczony)} zł\nP_51 (do zapłaty): "
                f"{formatuj_kwote(wynik.dane.p_51_do_zaplaty)} zł"
                + _tekst_zwrotu(wynik.dane)
                + _tekst_uwag(wynik.dane.uwagi_pozycji),
            )
        elif id_polecenia == _POL_UZGODNIJ:
            self._przycisk_uzgodnij.setEnabled(True)
            if not isinstance(wynik, RaportUzgodnienia):
                return
            okno = QMessageBox(self)
            okno.setIcon(
                QMessageBox.Icon.Information if wynik.zgodne else QMessageBox.Icon.Warning
            )
            okno.setWindowTitle("Uzgodnienie KPIR ↔ JPK")
            okno.setTextFormat(Qt.TextFormat.PlainText)
            okno.setText(wynik.tekst_raportu())
            okno.setStandardButtons(QMessageBox.StandardButton.Ok)
            okno.exec()
        elif id_polecenia == _POL_PODGLAD_ZAPISU:
            self._ustaw_przyciski_generowania()
            if not isinstance(wynik, PodgladV7):
                return
            if OknoPodgladuJpk(self, wynik).exec() == QDialog.DialogCode.Accepted:
                self._zapisz_z_podgladu(wynik)
        elif id_polecenia in (_POL_PODGLAD_JPK, _POL_PODGLAD_JPK_PLIK):
            self._ustaw_przyciski_generowania()
            if not isinstance(wynik, PodgladJPK):
                return
            PodgladJPKDialog(
                f"Podgląd {self._rodzaj_zlecenia}", wynik.tekst(), parent=self
            ).exec()
        elif id_polecenia == _POL_PODGLAD_UPO:
            self._ustaw_przyciski_generowania()
            if wynik is None:
                QMessageBox.information(
                    self,
                    "Brak UPO",
                    "Za ten okres nie ma jeszcze UPO: wysyłka nie poszła albo "
                    "urząd nie potwierdził przyjęcia.",
                )
                return
            if not isinstance(wynik, PodgladUPO):
                return
            PodgladJPKDialog("Podgląd UPO", wynik.tekst(), parent=self).exec()
        elif id_polecenia == _POL_PODGLAD_UPO_PLIK:
            self._ustaw_przyciski_generowania()
            if not isinstance(wynik, PodgladUPO):
                return
            PodgladJPKDialog("Podgląd UPO", wynik.tekst(), parent=self).exec()
        elif id_polecenia == _POL_STAN_PROB:
            if not isinstance(wynik, tuple):
                return
            self._pokaz_stan_prob(wynik)
        elif id_polecenia == _POL_NADWYZKA_OTWARCIA:
            self._przycisk_nadwyzki.setEnabled(True)
            okres, kwota = self._nadwyzka_wyslana
            # Usługa oddaje poprzednią kwotę, a `None` znaczy, że wcześniej nic nie było. Tak samo jak CLI.
            if wynik is None:
                zdanie = f"Zapisano nadwyżkę z poprzedniej deklaracji za {okres}: {kwota} zł."
            else:
                zdanie = f"Nadwyżka za {okres} była {wynik} zł i została zmieniona na {kwota} zł."
            self._pole_nadwyzki.clear()
            QMessageBox.information(self, "Zapisano", f"{zdanie} Wygeneruj JPK za ten okres ponownie.")
        elif id_polecenia == _POL_ZEROWA:
            self._ustaw_zajetosc_kursu(False)
            QMessageBox.information(
                self,
                "Zerowa sprzedaż VAT",
                f"Zerowa sprzedaż VAT za {self._rok_zerowej} r. zapisana. Rozliczenie kwartalne liczy ją jako zero.",
            )
        elif id_polecenia == _POL_ZEROWA_COFNIJ:
            self._ustaw_zajetosc_kursu(False)
            QMessageBox.information(
                self,
                "Zerowa sprzedaż VAT",
                f"Potwierdzenie zerowej sprzedaży za {self._rok_zerowej} r. cofnięte.",
            )
        elif id_polecenia == _POL_KURS:
            self._ustaw_zajetosc_kursu(False)
            assert isinstance(wynik, KursMalego)
            QMessageBox.information(
                self,
                "Kurs euro",
                f"Potwierdzono kurs euro na {wynik.rok} r.: {wynik.kurs} zł "
                f"(tabela {wynik.tabela}, dzień kursu {wynik.dzien_kursu.isoformat()}).",
            )
        elif id_polecenia == _POL_KURS_ODCZYT:
            self._ustaw_zajetosc_kursu(False)
            assert self._rok_odczytu is not None and (wynik is None or isinstance(wynik, KursMalego))
            QMessageBox.information(self, "Kurs euro", zdanie_kursu(wynik, self._rok_odczytu))
        elif id_polecenia == _POL_ZAMKNIJ_PROBE:
            self._przycisk_zamknij_probe.setEnabled(True)
            self._wyczysc_stan_wysylki()
            QMessageBox.information(self, "Zamknięto", f"Próba wysyłki zamknięta (id {wynik}).")
        elif id_polecenia == _POL_DOPYTAJ_STATUS:
            self._przycisk_dopytaj_status.setEnabled(True)
            if not isinstance(wynik, WynikWysylkiIZapisu):
                return
            self._wyczysc_stan_wysylki()
            self._zablokuj_przyjety_plik()
            tekst = (
                f"Bramka odpowiedziała za {wynik.okres}: status {wynik.status}, numer referencyjny: "
                f"{wynik.wynik.numer_referencyjny}"
            )
            if wynik.sciezka_upo:
                tekst += f"\nUPO: {self._opis_pliku(wynik.sciezka_upo)}"
                self._panel_upo.ustaw_pliki([wynik.sciezka_upo])
            if wynik.srodowisko == "test":
                tekst += f"\n{UWAGA_SRODOWISKO_TEST}"
            QMessageBox.information(self, "Status wysyłki", tekst)
        elif id_polecenia == _POL_WYSLIJ:
            self._wyczysc_stan_wysylki()
            if not isinstance(wynik, WynikWysylkiIZapisu):
                self._przycisk_wyslij.setEnabled(True)
                return
            self._zablokuj_przyjety_plik()
            tekst = (
                f"Wysłano {self._rodzaj_zlecenia} za {wynik.okres} — numer referencyjny: "
                f"{wynik.wynik.numer_referencyjny}, status: {wynik.status}"
            )
            if wynik.sciezka_upo:
                tekst += f"\nUPO: {self._opis_pliku(wynik.sciezka_upo)}"
                self._panel_upo.ustaw_pliki([wynik.sciezka_upo])
            if wynik.srodowisko == "test":
                tekst += f"\n{UWAGA_SRODOWISKO_TEST}"
            QMessageBox.information(self, "Wysłano do e-bramki", tekst)
        elif id_polecenia == _POL_EKSPORT_REJESTRU:
            if wynik is None:
                QMessageBox.information(
                    self,
                    "Nic do eksportu",
                    "Rejestr VAT za ten rok jest pusty — nic do wyeksportowania.",
                )
            else:
                self._panel_rejestrow.ustaw_pliki([str(wynik)])
                QMessageBox.information(self, "Rejestr VAT zapisany", f"Zapisano: {self._opis_pliku(str(wynik))}")
        elif id_polecenia == _POL_GENERUJ_PKPIR:
            self._przycisk_generuj_pkpir.setEnabled(True)
            if not isinstance(wynik, WynikGeneracjiPKPIR):
                return
            self._panel_pkpir.ustaw_pliki([wynik.sciezka_xml])
            self._etykieta_pkpir.setText(
                f"Zapisano: {self._opis_pliku(wynik.sciezka_xml)} — P_4 (dochód roczny): "
                f"{formatuj_kwote(wynik.dane.dochod)} zł"
            )
        elif id_polecenia == _POL_GENERUJ_ST:
            self._przycisk_generuj_st.setEnabled(True)
            if not isinstance(wynik, WynikGeneracjiST):
                return
            self._panel_st.ustaw_pliki([wynik.sciezka_xml])
            uwagi = "".join(f"\n{ostrzezenie}" for ostrzezenie in wynik.ostrzezenia)
            self._etykieta_st.setText(
                f"Zapisano: {self._opis_pliku(wynik.sciezka_xml)} — {len(wynik.dane.wiersze)} "
                f"składników w ewidencji.{uwagi}"
            )

    def _zablokuj_przyjety_plik(self) -> None:
        """Bramka przyjęła plik (przy wysyłce albo po dopytaniu o status): drugi klik wysłałby ten sam plik
        ponownie (C098#8)."""
        self._przycisk_wyslij.setEnabled(False)
        self._przycisk_wyslij.setToolTip(
            "Ten plik został już przyjęty przez bramkę. Ponowna wysyłka wymaga nowej generacji."
        )

    def _opis_pliku(self, sciezka: str | Path) -> str:
        return opis_pliku(sciezka, tryb_zdalny=self._watek.tryb_zdalny)

    def _pokaz_dane_okresu(self, dane) -> None:
        self._dane_okresu = dane
        self._model_sprzedaz.ustaw_wiersze(dane.sprzedaz)
        self._model_zakup.ustaw_wiersze(dane.zakup)
        self._odswiez_sumy()

    def _odswiez_sumy(self) -> None:
        """Napis sum zależy od metody, a ta przychodzi osobną odpowiedzią po rejestrach, więc napis składa się
        przy każdej z nich. Przy metodzie kwartalnej dane są ewidencją miesiąca: P_51 „do zapłaty” nie jest
        kwotą tego miesiąca, więc go nie ma (C098#6). Kwota do zapłaty idzie z deklaracji kwartalnej."""
        dane = self._dane_okresu
        if dane is None:
            self._etykieta_sumy.setText("")
            return
        # Podatnik kwartalny: ewidencja miesiąca bez P_39 (nadwyżka z poprzedniego kwartału należy do deklaracji).
        if self._kwartalna:
            self._etykieta_sumy.setText(
                "Ewidencja miesiąca (metoda kwartalna, nie deklaracja): "
                f"P_37 (podstawa): {formatuj_kwote(dane.p_37_suma_podstaw)} zł — "
                f"P_38 (należny) za miesiąc: {formatuj_kwote(dane.p_38_podatek_nalezny)} zł — "
                f"{NAZWA_NALICZONEGO_MIESIACA}: {formatuj_kwote(dane.podatek_naliczony_okresu)} zł. "
                "Kwota do zapłaty dotyczy całego kwartału i jest w JPK_V7K za ostatni miesiąc kwartału."
            )
            return
        # P_48 i dalsze idą z P_39. Gdy P_39 nie jest znane, okno pokazuje powód zamiast kwot: zero byłoby zgadywaniem.
        if dane.p_39_powod:
            zalezne = f"P_48, P_51, P_53 i P_62 nieznane: {dane.p_39_powod}"
        else:
            zalezne = (
                f"P_48 (naliczony): {formatuj_kwote(dane.p_48_podatek_naliczony)} zł — "
                f"P_51 (do zapłaty): {formatuj_kwote(dane.p_51_do_zaplaty)} zł — "
                f"P_53 (nadwyżka naliczonego): {formatuj_kwote(dane.p_53_nadwyzka_naliczonego)} zł — "
                f"P_62 (do przeniesienia): {formatuj_kwote(dane.p_62_do_przeniesienia)} zł"
            )
        self._etykieta_sumy.setText(
            f"P_37 (podstawa): {formatuj_kwote(dane.p_37_suma_podstaw)} zł — "
            f"P_38 (należny): {formatuj_kwote(dane.p_38_podatek_nalezny)} zł — "
            f"{zalezne}"
        )

    def _potwierdz_kurs(self) -> None:
        # Kurs NBP wpisuje człowiek na żądanie; ta sama funkcja co `maly-podatnik kurs zapisz` i strona.
        rok, zatwierdzono = QInputDialog.getInt(
            self, "Kurs euro małego podatnika", "Rok podatkowy:", date.today().year, 2000, 2100
        )
        if not zatwierdzono:
            return
        self._ustaw_zajetosc_kursu(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_KURS,
            polecenia.potwierdz_kurs_malego_podatnika,
            opis=f"Kurs euro dla małego podatnika na {rok}.",
            rok=rok,
        )


    def _pokaz_kurs(self) -> None:
        # Odczyt zapisanego kursu: czysty odczyt bez sieci, ta sama funkcja co CLI `maly-podatnik` i strona.
        rok, zatwierdzono = QInputDialog.getInt(
            self, "Kurs euro małego podatnika", "Rok podatkowy:", date.today().year, 2000, 2100
        )
        if not zatwierdzono:
            return
        self._rok_odczytu = rok
        self._ustaw_zajetosc_kursu(True)
        self._kontekst.wyslij(self._watek, _POL_KURS_ODCZYT, polecenia.kurs_malego_podatnika, rok=rok)


    def _potwierdz_zerowa_sprzedaz(self) -> None:
        # Zerowa sprzedaż wpisuje człowiek; ta sama funkcja co `maly-podatnik zerowa-sprzedaz potwierdz` i strona.
        rok, zatwierdzono = QInputDialog.getInt(
            self, "Zerowa sprzedaż VAT", "Rok, za który sprzedaż była zerowa:", date.today().year - 1, 2000, 2100
        )
        if not zatwierdzono:
            return
        self._rok_zerowej = rok
        self._ustaw_zajetosc_kursu(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZEROWA,
            polecenia.potwierdz_zerowa_sprzedaz_vat,
            opis=f"Zerowa sprzedaż VAT za {rok} r.",
            rok=rok,
        )


    def _cofnij_zerowa_sprzedaz(self) -> None:
        # Cofnięcie tej samej funkcją co `maly-podatnik zerowa-sprzedaz cofnij` i strona.
        rok, zatwierdzono = QInputDialog.getInt(
            self, "Zerowa sprzedaż VAT", "Rok, którego potwierdzenie cofasz:", date.today().year - 1, 2000, 2100
        )
        if not zatwierdzono:
            return
        self._rok_zerowej = rok
        self._ustaw_zajetosc_kursu(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZEROWA_COFNIJ,
            polecenia.cofnij_zerowa_sprzedaz_vat,
            opis=f"Cofnięcie zerowej sprzedaży VAT za {rok} r.",
            rok=rok,
        )

    def _ustaw_zajetosc_kursu(self, zajety: bool) -> None:
        for przycisk in self._przyciski_kursu_i_zerowej:
            przycisk.setEnabled(not zajety)

    def _blad_kursu_i_zerowej(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajetosc_kursu(False)
        pokaz_blad_domenowy(self, wyjatek)

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        #: `_wynik_gotowy`
        # wyżej ma tę zapadkę, `_blad` jej nie miała — błąd zaległego
        # zlecenia (z podmiotu, który właściciel już opuścił) pokazywałby
        # okno komunikatu albo wpisywał stan 6 opisujące podmiot, który
        # nie jest już na ekranie.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_STATUS_VAT:
            self._etykieta_status_vat.setText(
                "Nie udało się ustalić statusu VAT — patrz okno komunikatu."
            )
        elif id_polecenia == _POL_REJESTRY:
            # Odczyt rejestrów odmówił dla tego okresu: wyniki poprzedniego nie mogą zostać na ekranie.
            self._zrzuc_wynik_okresu()
        elif id_polecenia == _POL_EKSPORT_REJESTRU:
            pass
        elif id_polecenia == _POL_GENERUJ_V7M:
            self._przycisk_generuj_v7m.setEnabled(True)
            self._przycisk_wyslij.setEnabled(self._wyslij_przed_zapisem)
        elif id_polecenia == _POL_UZGODNIJ:
            self._przycisk_uzgodnij.setEnabled(True)
        elif id_polecenia in (
            _POL_PODGLAD_JPK,
            _POL_PODGLAD_JPK_PLIK,
            _POL_PODGLAD_UPO,
            _POL_PODGLAD_UPO_PLIK,
        ):
            self._ustaw_przyciski_generowania()
        elif id_polecenia == _POL_WYSLIJ:
            # Stan 6 (docstring modułu): bramka nie ODPOWIEDZIAŁA wcale —
            # usługa oddaje wtedy `VatJpkError` z kodem `KOD_WYNIK_NIEZNANY`,
            # odróżniony od odmowy `jpk.bramka`,
            # które opisuje ODPOWIEDŹ bramki (odrzucenie), zawsze już
            # zapisaną w `jpk_v7m_wysylka`. Tylko ten pierwszy przypadek
            # dostaje trwałe zdanie na ekranie zamiast modalnego okna —
            # to sytuacja bez rozstrzygnięcia, nie jednorazowy błąd.
            zlecona = self._zlecona_wysylka
            if zlecona is not None:
                okres, rodzaj = zlecona
                if getattr(wyjatek, "kod", None) == KOD_WYNIK_NIEZNANY:
                    self._pokaz_wysylke_nierozstrzygnieta(wyjatek, okres=okres, rodzaj=rodzaj)
                    return
                # Inne błędy zostawiają próbę otwartą albo nie, zależnie od miejsca awarii w `uslugi.jpk`:
                # o stanie decyduje baza, nie typ wyjątku. Pytamy o okres WYSŁANEJ wysyłki, nie pokazany w polu.
                self._blad_wysylki_oczekujacy = wyjatek
                self._zapytaj_o_stan_prob(okres)
                return
        elif id_polecenia in (_POL_ZAKUPY, _POL_ZWIAZEK):
            # Te polecenia nie blokują żadnego przycisku, więc błąd idzie od razu do okna.
            # Odmowa usługi (np. art. 91 ust. 7a przy zakupie środka trwałego) nie może zniknąć po cichu.
            pass
        elif id_polecenia == _POL_GENERUJ_PKPIR:
            self._przycisk_generuj_pkpir.setEnabled(True)
        elif id_polecenia == _POL_GENERUJ_ST:
            self._przycisk_generuj_st.setEnabled(True)
        elif id_polecenia == _POL_PODGLAD_ZAPISU:
            self._ustaw_przyciski_generowania()
        else:
            return
        pokaz_blad_domenowy(self, wyjatek)

    def _pokaz_wysylke_nierozstrzygnieta(
        self, wyjatek: BaseException | None, *, okres: str, rodzaj: str
    ) -> None:
        """Stan 6 — usługa zewnętrzna niedostępna.

        Dane lokalne (rejestry powyżej, plik XML już zapisany na dysku)
        zostają na ekranie bez zmian — ta metoda dotyka WYŁĄCZNIE
        przycisku wysyłki i zdania obok niego. Wysyłka zostaje wyłączona
        ŚWIADOMIE, nie przez zapomnienie: ponowna próba na ślepo grozi
        drugą deklaracją za ten sam okres w urzędzie, gdy tamta pierwsza
        jednak doszła — dokładnie to, przed czym broni domenowy
        `jpk.nierozstrzygnieta_wysylka` przy kolejnej
        próbie wysłania."""
        self._okres_stanu = okres
        przyczyna = "program nie zna wyniku tej próby" if wyjatek is None else f"{type(wyjatek).__name__}: {wyjatek}"
        self._etykieta_stan_wysylki.setText(
            f"<b>Wysyłka {rodzaj} za {okres} nie ma rozstrzygnięcia</b> — bramka "
            "Ministerstwa Finansów nie potwierdziła wyniku ("
            f"{przyczyna}). "
            "Program NIE WIE, czy deklaracja dotarła do urzędu, więc wysyłka "
            "jest zablokowana, dopóki to się nie wyjaśni — ponowna próba na "
            "ślepo grozi drugą deklaracją za ten sam okres. Sprawdź w "
            f"e-Urzędzie Skarbowym, czy plik za {okres} jest "
            "zarejestrowany, zanim spróbujesz ponownie. Rejestry i "
            f"wygenerowany plik {rodzaj} powyżej pozostają bez zmian — to dane "
            "lokalne, niezależne od tego, czy bramka odpowiada."
        )
        self._etykieta_stan_wysylki.setVisible(True)
        self._przycisk_zamknij_probe.setVisible(True)
        self._przycisk_zamknij_probe.setEnabled(True)
        self._przycisk_dopytaj_status.setVisible(True)
        self._przycisk_dopytaj_status.setEnabled(True)
        self._przycisk_wyslij.setEnabled(False)
        self._przycisk_wyslij.setToolTip(
            "Zablokowane: poprzednia wysyłka za ten okres nie ma rozstrzygnięcia "
            "(bramka nie odpowiedziała). Sprawdź w e-Urzędzie Skarbowym, czy "
            "deklaracja jest zarejestrowana, zanim spróbujesz ponownie."
        )

    def _zapisz_nadwyzke_otwarcia(self) -> None:
        """P_39 za pokazany okres z deklaracji złożonej poza programem: ta sama funkcja co `jpk nadwyzka-otwarcia`
        i strona. Pusta albo zła kwota odmawia po stronie usługi, z komunikatem."""
        # Okres z formularza, tak jak w stronie i w CLI. `_okres_stanu` zostaje z nierozstrzygniętej próby
        # i po jej zamknięciu wskazywałby inny miesiąc niż ten, który użytkownik właśnie wpisał.
        okres = self._okres()
        if okres is None:
            return
        self._nadwyzka_wyslana = (okres, self._pole_nadwyzki.text())
        self._przycisk_nadwyzki.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_NADWYZKA_OTWARCIA,
            polecenia.ustaw_nadwyzke_otwarcia_jpk,
            okres=okres,
            kwota=self._pole_nadwyzki.text(),
            opis=f"Nadwyżka z poprzedniej deklaracji za {okres}",
        )

    def _blad_nadwyzki_otwarcia(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk_nadwyzki.setEnabled(True)
        pokaz_blad_domenowy(self, wyjatek)

    def _zamknij_probe(self) -> None:
        """Zamknięcie nierozstrzygniętej próby za okres z zdania stanu (ten, który poszł do bramki). Numer referencyjny
        z e-US znaczy, że urząd deklarację przyjął; pusty znaczy, że deklaracji nie ma w urzędzie. Dopiero
        potwierdzenie zleca wywołanie, to samo co CLI i strona."""
        okres = self._okres_stanu
        if okres is None:
            return
        rodzaj: str | None = None
        if len(self._otwarte_rodzaje) > 1:
            # Dwie otwarte próby za okres: program nie zgaduje, którą zamknąć. Wybiera operator, tak jak CLI.
            wybor, ok_rodzaj = QInputDialog.getItem(
                self,
                "Rodzaj próby wysyłki",
                f"Za {okres} są dwie nierozstrzygnięte próby. Którą zamykasz?",
                list(self._otwarte_rodzaje),
                0,
                False,
            )
            if not ok_rodzaj:
                return
            rodzaj = wybor
        numer, ok = QInputDialog.getText(
            self,
            "Zamknąć próbę wysyłki",
            f"Sprawdź w e-Urzędzie Skarbowym deklarację za {okres}.\n"
            "Wpisz numer referencyjny, jeśli urząd ją przyjął.\n"
            "Zostaw pole puste, jeśli deklaracji za ten okres nie ma w urzędzie.",
        )
        if not ok:
            return
        numer = numer.strip()
        if numer:
            tekst = (
                f"Zamykasz próbę wysyłki za {okres} jako przyjętą pod numerem {numer}. Zrób to tylko wtedy, "
                "gdy e-Urząd potwierdza przyjęcie tej deklaracji."
            )
        else:
            tekst = (
                f"Zamykasz próbę wysyłki za {okres} jako odrzuconą. Zrób to tylko wtedy, gdy w e-Urządzie "
                "Skarbowym sprawdziłeś, że deklaracja za ten okres NIE jest zarejestrowana. Od tej chwili "
                "kolejna wysyłka za ten okres jest możliwa i może dać drugą deklarację w urzędzie."
            )
        odpowiedz = QMessageBox.question(
            self,
            "Zamknąć próbę wysyłki?",
            tekst,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._przycisk_zamknij_probe.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAMKNIJ_PROBE,
            potwierdzone_w_dialogu(self._watek, polecenia.zamknij_probe_jpk),
            okres=okres,
            srodowisko=srodowisko_wysylki_jpk(self._cfg),
            numer_referencyjny=numer,
            rodzaj=rodzaj,
            opis=f"Zamknięcie próby wysyłki {rodzaj or 'JPK'} za {okres} ({'przyjętej' if numer else 'odrzuconej'})",
        )

    def _blad_zamkniecia_probe(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk_zamknij_probe.setEnabled(True)
        pokaz_blad_domenowy(self, wyjatek)

    def _dopytaj_status(self) -> None:
        """Dopytanie bramki o status wysyłki za okres wiszącej próby na ekranie (także odczytanej z bazy
        po ponownym uruchomieniu). Ta sama funkcja co CLI `jpk dopytaj-status`: zapisuje wynik i UPO,
        a gdy bramka wciąż przetwarza, próba zostaje otwarta."""
        okres = self._okres_stanu
        if okres is None:
            return
        self._przycisk_dopytaj_status.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_DOPYTAJ_STATUS,
            polecenia.dopytaj_status_jpk,
            okres=okres,
            srodowisko=srodowisko_wysylki_jpk(self._cfg),
            client=self._http_klient_testowy,
            opis=f"Dopytanie bramki o status wysyłki JPK za {okres}",
        )

    def _blad_dopytania_status(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk_dopytaj_status.setEnabled(True)
        # Odrzucenie przy dopytaniu zamyka próbę w bazie, więc sam wyjątek nie mówi, czy próba wisi. Stan
        # czytamy z bazy tak jak po błędzie wysyłki, a wyjątek idzie na ekran razem z tym stanem.
        okres = self._okres_stanu
        if okres is None:
            pokaz_blad_domenowy(self, wyjatek)
            return
        self._blad_wysylki_oczekujacy = wyjatek
        self._zapytaj_o_stan_prob(okres)

    def _zapytaj_o_stan_prob(self, okres: str | None = None) -> None:
        """Pytanie o wiszące próby za okres: ten, który poszł do bramki, albo pokazany w polu."""
        if okres is None:
            okres = self._okres()
            if okres is None:
                return
        self._okres_zapytania_stanu = okres
        self._kontekst.wyslij(
            self._watek,
            _POL_STAN_PROB,
            polecenia.otwarte_proby_wysylki_jpk,
            okres,
            opis=f"Stan prób wysyłki JPK za {okres}",
        )

    def _pokaz_stan_prob(self, rodzaje: tuple[str, ...]) -> None:
        """Odpowiedź o nierozstrzygnięte próby za pokazany okres. Wisząca próba to trwałe zdanie i zablokowana
        wysyłka, bez względu na to, jak wyglądał błąd. Gdy nic nie wisi, a błąd był inny niż zerwanie
        połączenia, wraca modalne okno błędu, a wysyłka jest znowu dostępna."""
        blad, self._blad_wysylki_oczekujacy = self._blad_wysylki_oczekujacy, None
        okres = self._okres_zapytania_stanu
        if okres is None:
            return
        if okres != self._pole_okres.text().strip():
            # Odpowiedź o okres, który nie jest pokazany, nie rusza ekranu. Błąd wysyłki i tak trzeba pokazać.
            if blad is not None:
                pokaz_blad_domenowy(self, blad)
            return
        self._otwarte_rodzaje = rodzaje
        if rodzaje:
            self._pokaz_wysylke_nierozstrzygnieta(blad, okres=okres, rodzaj=" i ".join(rodzaje))
            return
        self._wyczysc_stan_wysylki()
        if blad is not None:
            self._przycisk_wyslij.setEnabled(True)
            pokaz_blad_domenowy(self, blad)

    def _blad_stanu_prob(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        # Bez odpowiedzi nie wiadomo, czy próba wisi: wysyłka zostaje wyłączona. Pierwotny błąd wysyłki idzie
        # na ekran przed błędem odczytu, bo bez niego nie wiadomo, co się z wysyłką stało.
        blad_wysylki, self._blad_wysylki_oczekujacy = self._blad_wysylki_oczekujacy, None
        self._przycisk_wyslij.setEnabled(False)
        if blad_wysylki is not None:
            pokaz_blad_domenowy(self, blad_wysylki)
        pokaz_blad_domenowy(self, wyjatek)

    def _wyczysc_stan_wysylki(self) -> None:
        self._otwarte_rodzaje = ()
        self._etykieta_stan_wysylki.setVisible(False)
        self._etykieta_stan_wysylki.setText("")
        self._przycisk_zamknij_probe.setVisible(False)
        self._przycisk_dopytaj_status.setVisible(False)
        rodzaj = "JPK" if self._kwartalna is None else ("JPK_V7K" if self._kwartalna else "JPK_V7M")
        self._przycisk_wyslij.setToolTip(
            f"Wymaga najpierw wygenerowania {rodzaj} dla tego samego okresu."
        )
