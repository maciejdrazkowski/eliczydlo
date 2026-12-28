"""Kreator wystawiania faktury sprzedaży.

Sekwencja (żaden krok nie liczy ani nie zapisuje nic samodzielnie —
GUI jest cienkim klientem):

1. Otwarcie kreatora sprawdza (wątek roboczy) niedokończony szkic tego
   roku (`faktury.widok.szkic_do_wznowienia`) — jeśli istnieje, banner
   pokazuje to JAWNIE i pola formularza wypełniają się treścią szkicu
   (wznowienie nie dzieje się po cichu).
2. "Sprawdź NIP" woła (wątek roboczy) `uslugi.kontrahenci.sprawdz_i_zapisz_cache`
   — biała lista NA DZIEŃ dzisiejszy, wynik trafia do cache.
   Niezweryfikowany kontrahent to WIDOCZNE, twarde
   ostrzeżenie w oknie, nie cicha zgoda.
3. "Wystaw fakturę" liczy sumy WYŁĄCZNIE przez `faktury.model.podsumuj_pozycje`
   i pokazuje `PotwierdzenieWysylkiDialog` PRZED jakimkolwiek
   wywołaniem wystawiającego (wysyłka do
   KSeF jest nieodwracalna).
4. Po potwierdzeniu — `wystaw_fakture` na wątku roboczym. Wyjątek
   `PodatkiError` z art. 9a (kod `podatki.ryzyko_utraty_liniowego`) pokazuje `Modal9aDialog`
   zamiast zwykłego okna błędu; potwierdzenie w tym modalu ponawia
   wywołanie z `potwierdzono_9a=True` — dziennik zdarzeń zapisuje to
   sam `faktury.wystaw.wystaw`.

## Stan 6 (usługa zewnętrzna niedostępna) — dwie ścieżki, dwa zdania

Zasada: dane lokalne
zostają widoczne, wyszarza się WYŁĄCZNIE to, co wymaga sieci. Ten dialog
rozmawia z siecią w DWÓCH niezależnych miejscach i **awaria każdego z nich
znaczy co innego**, więc dostają osobne komunikaty, a nie jeden wspólny:

- **Biała lista VAT** (`_POL_SPRAWDZ_NIP`) — sprawdzenie POMOCNICZE.
  Jego brak nie przeszkadza wystawić faktury (art. nie wymaga, a właściciel
  ma prawo wystawić mimo braku wpisu — patrz `_pokaz_sukces`). Awaria łącza
  wpisuje zdanie do `_etykieta_weryfikacji` i **nie blokuje niczego**.

- **Wysyłka do KSeF** (`_POL_WYSTAW`) — nieodwracalny zapis w rejestrze
  urzędowym. Tu `httpx.TransportError` **NIE znaczy „nic się nie stało"**:
  `faktury/wystaw.py` (przy `otworz_probe`) dokumentuje to wprost —
  „timeout i zerwane połączenie wyglądają tak samo po stronie klienta
  niezależnie od tego, co zdążył zrobić serwer", więc próba zostaje
  OTWARTA. Dlatego komunikat stanu 6 tutaj **nie wolno**, żeby brzmiał
  „faktura nie została wysłana" — to byłoby policzenie warunku
  niepotwierdzonego jako niespełniony i wprost zaproszenie do wystawienia
  duplikatu w rejestrze urzędowym. Zdanie mówi, czego NIE WIADOMO, i
  odsyła do „Przerwane wysyłki" (`dialogi_proby_ksef.py`), czyli do
  jedynej ścieżki, która ten stan rozstrzyga po stronie KSeF.
  Przycisk „Wystaw fakturę" zostaje wyłączony Z POWODEM — nie dlatego, że
  brak sieci, tylko dlatego, że ponowienie na ślepo jest tu operacją
  niebezpieczną. Formularz (dane lokalne) zostaje w całości widoczny i
  edytowalny."""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable
from datetime import date
from typing import NamedTuple, cast

import httpx
from PySide6.QtCore import QDate, Qt, Signal
from PySide6.QtWidgets import (

    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.bledy import (
    BladFormularzaFakturyError,
    FakturaOdrzuconaError,
    FakturyError,
    NieprawidloweDaneError,
    OknoError,
    OssError,
    PodatkiError,
    WynikNierozstrzygniety,
    BladProgramuError,
)
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury.model import (

    STAWKI_DOPUSZCZONE,
    DaneFaktury,
    PozycjaFaktury,
    dzien_powstania_kursu_pit,
    dzien_powstania_kursu_vat,
    podsumuj_pozycje,
)
from eliczydlo.gui import polecenia, powloka, styl
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.dialogi_faktury import Modal9aDialog, ModalProguOssDialog, PotwierdzenieWysylkiDialog
from eliczydlo.gui.pole_daty import PoleDatyBezWartosciPoczatkowej
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.uklady import PoleWyboruZawijane, napis_zawijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import WatekZdalny, potwierdzone_w_dialogu
from eliczydlo.klienci.formularze_faktury import (
    PolaFaktury,
    WierszPozycji,
    pozycje_z_wierszy,
    przygotuj_dane_faktury,
    sprzedawca_z_konfiguracji,
)
from eliczydlo.klienci.wykonawca_zdalny import KOD_COMMAND_ID_ZREALIZOWANY, KOD_KOPIA_NIEAKTUALNA
from eliczydlo.klienci.zdalny_klient import OdmowaSerweraError
from eliczydlo.oss.model import OssPozycja
from eliczydlo.uslugi.faktury import WynikWystawieniaIZaksiegowania, tresc_wystawienia, zastrzezenie_po_wysylce
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe

_POL_SZKIC = "kreator_szkic"
_POL_SPRAWDZ_NIP = "kreator_sprawdz_nip"
_POL_WYSTAW = "kreator_wystaw"
_POL_ODEPNIJ = "kreator_odepnij_zastepowana"
_POL_KURS_VAT = "kreator_kurs_vat"
_POL_KURS_PIT = "kreator_kurs_pit"
_POL_STAN_POLECENIA = "kreator_stan_polecenia"
_POL_OSTRZEZENIE_RACHUNKU = "kreator_ostrzezenie_rachunku"
_ZDANIE_NIESPRAWDZONY = "Kontrahent jeszcze niesprawdzony w tej sesji."
_POL_WPIS_WYSTAWIENIA = "kreator_wpis_wystawienia"
_POL_WPIS_ODRZUCENIA = "kreator_wpis_odrzucenia"
_POL_ODRZUCONE = "kreator_odrzucone"

#: Wpisy dziennika serwera, które zostawia udane wystawienie (online i offline),
#: oraz wpis odrzucenia przez KSeF; `stan` polecenia podaje ich identyfikatory.
_OPERACJE_WYSTAWIENIA = ("faktura_wyslana_ksef", "faktura_offline")
_OPERACJA_ODRZUCENIA = "faktura_odrzucona_ksef"
#: Wpisy księgowania po wysyłce, które zostawiają fakturę w KSeF bez pełnego zapisu: `.nieudana`
#: (księgowanie wycofane) i `.nie_dokonczono` (PDF albo eksport po zatwierdzonym zapisie).
_OPERACJE_NIEDOKONCZONEGO_ZAPISU = (
    "faktura_zaksiegowanie.nieudana",
    "faktura_zaksiegowanie.nie_dokonczono",
    "faktura_dekretacja.nieudana",
    "faktura_dekretacja.nie_dokonczono",
)
#: Odmowa wpisu KPiR po wysyłce (`uslugi.faktury._zapisz_odmowe_kpir`): faktura jest w KSeF, a w KPiR jej nie ma.
_OPERACJA_ODMOWY_KPIR = "faktura_zaksiegowanie.odmowa_kpir"
_ZDANIE_ODMOWA_KPIR = (
    "Faktura JEST w KSeF, ale wpisu w KPiR NIE MA: KPiR odmówił przychodu po wysyłce. "
    "NIE WYSTAWIAJ TEJ FAKTURY PONOWNIE: drugie wysłanie to duplikat w KSeF. "
    "CO ZROBIĆ: przyczyna odmowy jest w dzienniku zdarzeń (`faktura_zaksiegowanie.odmowa_kpir`). "
    "Sposób domknięcia zależy od tej przyczyny. Nie wpisuj przychodu ręcznie do innego miesiąca."
)
_ZDANIE_NIEDOKONCZONY_ZAPIS = (
    "Faktura JEST w KSeF, ale program nie dokończył zapisu po wysyłce. "
    "NIE WYSTAWIAJ TEJ FAKTURY PONOWNIE: drugie wysłanie to duplikat w KSeF. "
    "CO ZROBIĆ: na ekranie Faktury sprzedaży użyj „Dokończ księgowanie”, który dopisze brakujące ogniwa."
)
_ZDANIE_WYSTAWIONA_BEZ_NUMERU = (
    "Serwer wykonał to polecenie — faktura ZOSTAŁA wystawiona. Zamknij kreator i "
    "sprawdź ją na liście faktur sprzedaży (lista odświeży się z kopii serwera)."
)
_ZDANIE_BEZ_WPISU_O_WYSTAWIENIU = (
    "Serwer zakończył to polecenie, ale nie ma wpisu o wystawieniu faktury — faktury NIE "
    "potwierdzono. Sprawdź listę faktur sprzedaży i „Przerwane wysyłki” na ekranie faktur, "
    "zanim wystawisz ją ponownie. Wysyłka mogła zostać przerwana po otwarciu próby."
)

_KOLUMNY_POZYCJI = (
    "Nazwa",
    "Ilość",
    "J.m.",
    "Cena netto",
    "Stawka VAT",
    "Zał. 15",
    "OSS: rodzaj",
    "OSS: stawka państwa (%)",
    "OSS: źródło stawki",
)
(
    _INDEKS_NAZWA,
    _INDEKS_ILOSC,
    _INDEKS_JM,
    _INDEKS_CENA,
    _INDEKS_STAWKA,
    _INDEKS_ZAL15,
    _INDEKS_OSS_RODZAJ,
    _INDEKS_OSS_STAWKA,
    _INDEKS_OSS_ZRODLO,
) = range(9)
#: Rodzaje sprzedaży OSS w kolejności listy rozwijanej; pierwszy wpis to brak oznaczenia (pusty napis).
_RODZAJE_OSS_OKNA = ("", "wsto", "tbe", "poza_oss", "ioss", "ioss_akcyza")


class _OpakowanieZaznaczenia(QWidget):
    """Komórka tabeli pozycji z checkboxem "Zał. 15", wyśrodkowanym w layoucie.

    Podklasa QWidget z typowanym polem `checkbox`, zamiast zwykłego QWidget
    z dynamicznie doczepionym atrybutem — stuby PySide6 nie znają
    dynamicznych atrybutów, więc odczyt `.checkbox` na gołym QWidget
    wymagałby `# type: ignore[attr-defined]` przy każdym użyciu. Tu
    wystarczy zwężenie typu zwróconego przez `cellWidget` (patrz
    `cast` w miejscach użycia)."""

    def __init__(self, checkbox: QCheckBox, towar: QComboBox) -> None:
        super().__init__()
        self.checkbox = checkbox
        self.towar = towar


def _data_z_pola(pole: QDateEdit) -> date:
    """`QDateEdit.date.toPython` w praktyce zawsze zwraca `datetime.date`
    (dla `QDate`), ale stuby PySide6 typują `toPython` jako zwykłe
    `object` — ta sama sygnatura obsługuje `QDate`, `QDateTime` i `QTime`
    naraz. To ograniczenie stubów, nie błąd tego kodu; `assert` niżej
    zamienia to w prawdziwe, sprawdzone w runtime zawężenie typu."""
    wynik = pole.date().toPython()
    assert isinstance(wynik, date)
    return wynik


class _BannerWznowienia(powloka.Banner):
    """`powloka.Banner` w stanie `STAN_WYMAGA_UWAGI`, z `setText`/`text`
    zamiast `ustaw`/`tresc` — WYŁĄCZNIE po to, żeby `_pokaz_wznowienie`
    (jedyny produkcyjny wołający) i istniejący test
    (`test_gui_faktury_sprzedaz.py`, sprawdza `dialog._banner_wznowienie
    .text`) mogły zostać przy dokładnie tym samym wywołaniu co przy
    zwykłym `QLabel`, który tu stał wcześniej. Ta zmiana usuwa jedyny w
    całym GUI inline `setStyleSheet` (ręczny banner z paddingiem 6px, poza
    skalą odstępów `styl.ODSTEP_*`) na rzecz jedynego miejsca stylu
    banera."""

    def setText(self, tekst: str) -> None:
        self.ustaw(powloka.STAN_WYMAGA_UWAGI, "", tekst)

    def text(self) -> str:
        return self.tresc()


class _Zlecenie(NamedTuple):
    """Zlecenie wysyłki zapamiętane przy potwierdzeniu. `opis` to wpis do dziennika w `wyslij`
    i nie idzie do polecenia; `kwargs` to argumenty nazwane polecenia."""

    polecenie: Callable[..., object]
    args: tuple[object, ...]
    opis: str
    kwargs: dict[str, object]


class KreatorFakturyDialog(QDialog):
    #: Emitowany po udanym wystawieniu — ekran listy odświeża dane.
    faktura_wystawiona = Signal()

    def __init__(
        self,
        cfg: Konfiguracja,
        watek: WatekBazy,
        stan: StanAplikacji,
        rok: int,
        parent: QWidget | None = None,
        *,
        http_klient_testowy: object | None = None,
    ) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        #: Powłoka okna — wiązana LENIWIE, przy pierwszym
        #: zleceniu (patrz `dialogi.PowlokaEkranu`). Od tej pory każde
        #: zlecenie idzie przez `self._kontekst.wyslij(self._watek, ...)`
        #: zamiast `self._watek.wykonaj`, a każda odpowiedź jest
        #: sprawdzana `przyjmij` — inaczej wynik zlecony dla podmiotu A
        #: wpadałby do dialogu otwartego nad podmiotem B. Czwarty argument
        #: (`na_zmiane_podmiotu`) jest tu celowo pominięty — ten dialog
        #: jest MODALNY (`exec`), więc dopóki jest otwarty, użytkownik
        #: nie ma jak sięgnąć do listy podmiotów w nagłówku okna; nie ma
        #: czego czyścić, a podłączanie sygnału do dialogu, który zaraz
        #: dostanie `deleteLater`, dokładałoby połączenie do sprzątania.
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip)
        self._stan = stan
        self._rok = rok
        self._numer_wznawiany: str | None = None
        # NIP, dla którego poszło ostatnie sprawdzenie, oraz nazwa i adres wstawione z jego wyniku.
        self._nip_sprawdzany: str | None = None
        self._nazwa_z_wykazu: str | None = None
        self._adres_z_wykazu: str | None = None
        # NIP, nazwa i adres nabywcy ze wznowionego szkicu (dopóki w formularzu są te same) oraz baner bez zdania o zastępowaniu.
        self._nabywca_szkicu: tuple[str, str, str] | None = None
        self._baner_bez_zastepowania = ""
        # Punkt wstrzyknięcia klienta HTTP dla testów (`httpx.Client` z
        # mockiem) — ten sam wzorzec co `faktury.wystaw.wystaw(..., http=None)`
        # i `kontrahenci.bialalista.sprawdz(..., client=None)`: `None`
        # (domyślne, produkcyjne) oznacza prawdziwą sieć.
        self._http = http_klient_testowy
        #: Stan 6 (usługa zewnętrzna niedostępna) dla ŚCIEŻKI WYSYŁKI —
        #: patrz docstring modułu. Podnoszone WYŁĄCZNIE przez
        #: `_ustaw_ksef_niedostepny`, nigdy przez awarię białej listy:
        #: tamta jest pomocnicza i niczego nie blokuje. Raz podniesiona
        #: NIE jest tu zdejmowana żadnym gestem w tym dialogu — w
        #: odróżnieniu od `screens/faktury_zakup.py`, gdzie „Odśwież"
        #: ponawia nieszkodliwy odczyt. Ponowienie wysyłki tej samej
        #: faktury bez rozstrzygnięcia otwartej próby jest ryzykiem
        #: duplikatu w rejestrze urzędowym, więc wyjściem jest zamknięcie
        #: kreatora i „Przerwane wysyłki", a nie przycisk tutaj.
        self._siec_niedostepna = False
        self._wysylka_w_toku = False
        #: Pytanie o wysyłkę czeka na odczyt ostrzeżenia o rachunku z wątku; `None`, gdy nic nie czeka.
        self._po_odczycie_rachunku: Callable[[str | None, str | None], None] | None = None
        self._ostatnia_wysylka: _Zlecenie | None = None

        self.setWindowTitle(f"Nowa faktura sprzedaży — rok {rok}")
        self.resize(760, 640)

        self._banner_wznowienie = _BannerWznowienia(powloka.STAN_WYMAGA_UWAGI)
        self._banner_wznowienie.setObjectName("kreator_banner_wznowienie")
        self._banner_wznowienie.setVisible(False)

        # --- kontrahent ---
        self._pole_nip = QLineEdit()
        self._przycisk_sprawdz_nip = QPushButton("Sprawdź NIP")
        self._przycisk_sprawdz_nip.setToolTip(
            "Sprawdza kontrahenta na białej liście VAT na datę sprzedaży "
            "i zapisuje wynik do cache."
        )
        self._etykieta_weryfikacji = QLabel(_ZDANIE_NIESPRAWDZONY)
        self._etykieta_weryfikacji.setWordWrap(True)
        self._etykieta_weryfikacji.setObjectName("kreator_wynik_weryfikacji")
        self._pole_nazwa = QLineEdit()
        self._pole_adres_l1 = QLineEdit()
        self._pole_adres_l2 = QLineEdit()

        pasek_nip = QHBoxLayout()
        pasek_nip.addWidget(self._pole_nip)
        pasek_nip.addWidget(self._przycisk_sprawdz_nip)

        formularz_kontrahent = QFormLayout()
        self._pole_kraj_nabywcy = QLineEdit("PL")
        self._pole_kraj_nabywcy.setMaxLength(2)
        self._pole_kraj_nabywcy.setToolTip(
            "Dwuliterowy kod ISO kraju nabywcy, np. PL albo DE. Dla nabywcy z Polski zostaw PL."
        )
        self._combo_rodzaj_id = QComboBox()
        self._combo_rodzaj_id.addItems(["nip", "vat_ue", "nr_id", "brak_id"])
        self._combo_rodzaj_id.setToolTip(
            "nip: krajowy NIP. vat_ue: numer VAT UE nabywcy z UE, bez prefiksu kraju. "
            "nr_id: identyfikator podatkowy spoza UE. "
            "brak_id: krajowy nabywca bez NIP (BrakID); pole NIP zostaje puste."
        )
        formularz_kontrahent.addRow("Identyfikator nabywcy:", pasek_nip)
        formularz_kontrahent.addRow("Kraj nabywcy (ISO):", self._pole_kraj_nabywcy)
        formularz_kontrahent.addRow("Rodzaj identyfikatora:", self._combo_rodzaj_id)
        self._checkbox_fp = PoleWyboruZawijane("Faktura do paragonu (FP): sprzedaż jest już w raporcie kasy RO")
        self._checkbox_fp.setToolTip(
            "Faktura do paragonu nie wchodzi do sum deklaracji, bo kwota jest już w raporcie kasy.\n"
            "Dla firmy paragon musi nieść numer nabywcy: NIP, numer VAT UE albo identyfikator spoza UE "
            "(art. 106b ust. 5 ustawy o VAT). Konsument go nie podaje."
        )
        formularz_kontrahent.addRow("", self._checkbox_fp)
        # GTU i TP idą do rejestru VAT i do JPK_V7M, tak jak w CLI (`--gtu`, `--tp`) i na stronie.
        self._pole_gtu = QLineEdit()
        self._pole_gtu.setPlaceholderText("np. 12 albo 01,12")
        self._pole_gtu.setToolTip(
            "Kody GTU po przecinku, np. 12 dla usług doradczych, prawnych i marketingowych. "
            "Puste pole to brak oznaczeń GTU. Nieznany kod odmawia przed wysyłką."
        )
        formularz_kontrahent.addRow("GTU (kody):", self._pole_gtu)
        self._checkbox_tp = PoleWyboruZawijane("Podmiot powiązany (oznaczenie TP)")
        self._checkbox_tp.setToolTip(
            "Oznaczenie TP w JPK_V7M: nabywca jest podmiotem powiązanym (art. 32 ust. 2 pkt 1 ustawy o VAT)."
        )
        formularz_kontrahent.addRow("", self._checkbox_tp)
        # Lista odrzuconych FV do zastąpienia: pierwsza pozycja to brak zastępowania, bez domyślnego wyboru.
        self._combo_zastepuje = QComboBox()
        self._combo_zastepuje.setToolTip(
            "Faktura odrzucona przez KSeF, której ta faktura zastępuje. Zastąpić można tylko odrzuconą, której nikt jeszcze nie zastąpił."
        )
        formularz_kontrahent.addRow("Zastępuje odrzuconą fakturę:", self._combo_zastepuje)
        self._checkbox_zmiana_daty = PoleWyboruZawijane("Potwierdzam inną datę sprzedaży niż na odrzuconej")
        formularz_kontrahent.addRow("", self._checkbox_zmiana_daty)
        self._checkbox_zbycie = PoleWyboruZawijane("Zbycie własnego środka trwałego albo wyposażenia w zawieszeniu")
        self._checkbox_zbycie.setToolTip(
            "Art. 25 ust. 2 pkt 3 ustawy Prawo przedsiębiorców: w zawieszeniu wolno zbywać tylko własne środki trwałe i wyposażenie."
        )
        formularz_kontrahent.addRow("", self._checkbox_zbycie)
        # Wybór człowieka, bez domyślnej wartości: pusty napis to odmowa tam, gdzie pole jest wymagane.
        self._combo_rozlicza_podatek = QComboBox()
        self._combo_rozlicza_podatek.addItems(["", "tak", "nie"])
        self._combo_rozlicza_podatek.setToolTip(
            "Wymagane przy np I: tak, gdy nabywca rozlicza podatek (odwrotne obciążenie). Dla innych stawek zostaw puste."
        )
        self._combo_posrednik = QComboBox()
        self._combo_posrednik.addItems(["", "tak", "nie"])
        self._combo_posrednik.setToolTip(
            "Wymagane przy WDT: tak, gdy wystawiasz jako pośrednik w uproszczonej procedurze trójstronnej. Dla innych stawek zostaw puste."
        )
        self._pole_vat_ue_ostatni = QLineEdit()
        self._pole_vat_ue_ostatni.setPlaceholderText("np. DE123456789")
        self._pole_vat_ue_ostatni.setToolTip(
            "Tylko dla pośrednika: numer VAT UE ostatniego w kolejności podatnika (art. 136 ust. 1 pkt 4)."
        )
        formularz_kontrahent.addRow("Nabywca rozlicza podatek (np I):", self._combo_rozlicza_podatek)
        formularz_kontrahent.addRow("Pośrednik w trójstronnej procedurze (WDT):", self._combo_posrednik)
        formularz_kontrahent.addRow("VAT UE ostatniego w kolejności:", self._pole_vat_ue_ostatni)
        # Znaczniki JST i GV (Podmiot2) bez domyślnej wartości: pusty wybór odmawia przed rezerwacją numeru.
        self._combo_jst = QComboBox()
        self._combo_jst.addItems(["", "tak", "nie"])
        self._combo_jst.setToolTip("Tak, gdy faktura dotyczy jednostki podrzędnej JST. Wybierz, program nie zgaduje.")
        self._pole_jst_nip = QLineEdit()
        self._pole_jst_nazwa = QLineEdit()
        self._combo_gv = QComboBox()
        self._combo_gv.addItems(["", "tak", "nie"])
        self._combo_gv.setToolTip("Tak, gdy faktura dotyczy członka grupy VAT (nabywcą jest wtedy grupa). Wybierz, program nie zgaduje.")
        self._pole_gv_nip = QLineEdit()
        self._pole_gv_nazwa = QLineEdit()
        formularz_kontrahent.addRow("Jednostka podrzędna JST (JST):", self._combo_jst)
        formularz_kontrahent.addRow("NIP jednostki JST (przy tak):", self._pole_jst_nip)
        formularz_kontrahent.addRow("Nazwa jednostki JST (przy tak):", self._pole_jst_nazwa)
        formularz_kontrahent.addRow("Faktura dotyczy członka grupy VAT (GV):", self._combo_gv)
        formularz_kontrahent.addRow("NIP członka grupy VAT (przy tak):", self._pole_gv_nip)
        formularz_kontrahent.addRow("Nazwa członka grupy VAT (przy tak):", self._pole_gv_nazwa)
        formularz_kontrahent.addRow("", self._etykieta_weryfikacji)
        formularz_kontrahent.addRow("Nazwa:", self._pole_nazwa)
        formularz_kontrahent.addRow("Adres, linia 1:", self._pole_adres_l1)
        formularz_kontrahent.addRow("Adres, linia 2:", self._pole_adres_l2)
        grupa_kontrahent = QGroupBox("Kontrahent")
        grupa_kontrahent.setLayout(formularz_kontrahent)

        # --- nagłówek faktury ---
        self._pole_miejsce = QLineEdit()
        self._data_wystawienia = QDateEdit(QDate.currentDate())
        self._data_wystawienia.setCalendarPopup(True)
        self._data_sprzedazy = QDateEdit(QDate.currentDate())
        self._data_sprzedazy.setCalendarPopup(True)
        # Dzisiejsza data to tylko podpowiedź. Usługa okresowa wymaga, żeby właściciel ją ustawił sam,
        # więc pamiętamy, czy ją ruszył (ręcznie albo przez szkic).
        self._data_sprzedazy_ustawiona = False
        self._data_sprzedazy.userDateChanged.connect(self._data_sprzedazy_zmieniona)
        # Wybór dzisiejszego dnia nie zmienia daty w polu, więc liczy się samo kliknięcie w kalendarzu.
        self._data_sprzedazy.calendarWidget().clicked.connect(self._data_sprzedazy_zmieniona)
        # Termin płatności startuje PUSTY w obu torach. Dzisiejsza data
        # byłaby odpowiedzią za właściciela (reguła 5) i trafiałaby do FA(3)
        # i do KSeF jako „płatne natychmiast”, czego nie da się cofnąć.
        # Brak wyboru to brak terminu, tak jak `faktury wystaw` bez `--termin`.
        # W torze ksiąg rachunkowych (spółka) brak terminu blokuje wysyłkę,
        # bo rozrachunek z odbiorcą bez wymagalności program nie zakłada.
        self._ksiegi_handlowe = prowadzi_ksiegi_handlowe(cfg)
        self._termin_platnosci = PoleDatyBezWartosciPoczatkowej()
        self._combo_tryb_vat = QComboBox()
        # Bez wartości z góry: tryb decyduje o JPK_V7M, więc program nie wybiera go za użytkownika.
        # Pusty wybór odmawia przed rezerwacją numeru (domena: „Pole tryb VAT”).
        self._combo_tryb_vat.addItems(["", "zwolniony_113", "vat"])
        # Tryb wystawienia: online wysyła od razu, offline24 dosyła do KSeF najpóźniej następnego dnia
        # roboczego po wystawieniu (art. 106nda ust. 1-2 ustawy o VAT). Domyślnie online.
        self._combo_tryb_wystawienia = QComboBox()
        self._combo_tryb_wystawienia.addItem("online (wysyłka od razu)", "online")
        self._combo_tryb_wystawienia.addItem("offline24 (dosyłka do następnego dnia roboczego)", "offline")
        # Decyduje o miesiącu, w którym faktura trafi do JPK_V7M
        # — dlatego stoi w nagłówku obok dat, a nie przy
        # pozycjach: dotyczy całej faktury, tak jak moment powstania
        # obowiązku podatkowego.
        self._checkbox_usluga_budowlana = PoleWyboruZawijane(
            "Usługa budowlana lub budowlano-montażowa"
        )
        self._checkbox_usluga_budowlana.setToolTip(
            "Obowiązek podatkowy w VAT powstaje wtedy z chwilą WYSTAWIENIA faktury\n"
            "(art. 19a ust. 5 pkt 3 lit. a ustawy o VAT), a nie z chwilą wykonania.\n"
            "Dotyczy tylko nabywcy będącego podatnikiem albo osobą prawną (art. 106b ust. 1 pkt 1).\n"
            "Przy nabywcy bez identyfikatora (BrakID) program takiej faktury nie wystawi.\n"
            "Przy przełomie miesiąca faktura trafia do innego JPK_V7M niż do księgi.\n"
            "To NIE jest to samo co załącznik nr 15 przy pozycji (podzielona płatność)."
        )
        self._pole_sprzedawca_adres_l1 = QLineEdit()
        self._pole_sprzedawca_adres_l2 = QLineEdit()

        self._pole_waluta = QLineEdit("PLN")
        self._pole_waluta.setMaxLength(3)
        self._pole_waluta.setToolTip(
            "Kod ISO waluty faktury, np. EUR. PLN to faktura krajowa bez kursów NBP."
        )
        self._pole_kurs_vat = QLineEdit()
        self._pole_kurs_vat.setPlaceholderText("kurs, np. 4,2500")
        self._pole_tabela_vat = QLineEdit()
        self._pole_tabela_vat.setPlaceholderText("tabela, np. 172/A/NBP/2026")
        self._pole_data_kursu_vat = QLineEdit()
        self._pole_data_kursu_vat.setPlaceholderText("data publikacji RRRR-MM-DD")
        self._pole_kurs_pit = QLineEdit()
        self._pole_kurs_pit.setPlaceholderText("kurs, np. 4,2600")
        self._pole_tabela_pit = QLineEdit()
        self._pole_tabela_pit.setPlaceholderText("tabela, np. 172/A/NBP/2026")
        self._pole_data_kursu_pit = QLineEdit()
        self._pole_data_kursu_pit.setPlaceholderText("data publikacji RRRR-MM-DD")
        self._przycisk_kurs_vat = QPushButton("Pobierz kurs VAT z NBP")
        self._przycisk_kurs_vat.clicked.connect(lambda: self._pobierz_kurs("vat"))
        self._przycisk_kurs_pit = QPushButton("Pobierz kurs KPiR z NBP")
        self._przycisk_kurs_pit.clicked.connect(lambda: self._pobierz_kurs("pit"))
        pasek_kurs_vat = QHBoxLayout()
        pasek_kurs_vat.addWidget(self._pole_kurs_vat)
        pasek_kurs_vat.addWidget(self._pole_tabela_vat)
        pasek_kurs_vat.addWidget(self._pole_data_kursu_vat)
        pasek_kurs_vat.addWidget(self._przycisk_kurs_vat)
        pasek_kurs_pit = QHBoxLayout()
        pasek_kurs_pit.addWidget(self._pole_kurs_pit)
        pasek_kurs_pit.addWidget(self._pole_tabela_pit)
        pasek_kurs_pit.addWidget(self._pole_data_kursu_pit)
        pasek_kurs_pit.addWidget(self._przycisk_kurs_pit)
        # Państwo zwolnienia SME (art. 113b ust. 1): pusty napis to zwykła faktura, bez wartości domyślnej.
        self._pole_zwolnienie_sme = QLineEdit()
        self._pole_zwolnienie_sme.setMaxLength(2)
        self._pole_zwolnienie_sme.setPlaceholderText("kod dwuliterowy, np. DE")
        self._pole_zwolnienie_sme.setToolTip(
            "Tylko przy trybie zwolnienia z art. 113. Faktura przejdzie, gdy numer EX i to państwo są "
            "wpisane w zakładce Zwolnienie SME."
        )
        formularz_naglowek = QFormLayout()
        formularz_naglowek.addRow("Miejsce wystawienia:", self._pole_miejsce)
        formularz_naglowek.addRow("Data wystawienia:", self._data_wystawienia)
        formularz_naglowek.addRow("Data sprzedaży:", self._data_sprzedazy)
        formularz_naglowek.addRow("Termin płatności:", self._termin_platnosci)
        formularz_naglowek.addRow("Tryb VAT:", self._combo_tryb_vat)
        formularz_naglowek.addRow("Zwolnienie SME, państwo:", self._pole_zwolnienie_sme)
        formularz_naglowek.addRow("Tryb wystawienia:", self._combo_tryb_wystawienia)
        self._checkbox_art19a_5pkt4 = PoleWyboruZawijane("Usługa z art. 19a ust. 5 pkt 4 (najem, dzierżawa, obsługa biurowa i podobne)")
        self._checkbox_art19a_5pkt4.setToolTip(
            "Obowiązek VAT z wystawieniem faktury, a przy spóźnieniu z terminem płatności (art. 19a ust. 7).\n"
            "Wymaga terminu płatności; zaliczka nie rodzi obowiązku (ust. 8 pkt 2)."
        )
        self._checkbox_art19a_ust3_4 = PoleWyboruZawijane("Usługa albo dostawa z art. 19a ust. 3 i 4 rozliczana okresami")
        self._checkbox_art19a_ust3_4.setToolTip(
            "Okres rozliczeniowy wpisuje użytkownik poniżej (od i do). Art. 106i ust. 8 ustawy o VAT zwalnia z limitu "
            "60 dni przed dostawą. Obowiązek VAT zostaje z upływem okresu, nie z terminem płatności."
        )
        self._checkbox_okresowa = PoleWyboruZawijane("Usługa rozliczana w okresach (art. 14 ust. 1e PIT)")
        self._checkbox_potwierdzenie_wywozu = PoleWyboruZawijane(
            "Eksport 0 EX do nabywcy z UE: towar wysłany poza UE (art. 2 pkt 8 lit. a ustawy o VAT)"
        )
        self._checkbox_potwierdzenie_wywozu.setToolTip(
            "Program nie zgaduje miejsca wysyłki. Bez tego potwierdzenia 0 EX dla nabywcy z UE się nie wystawi."
        )
        self._checkbox_okresowa.setToolTip(
            "Przychód w KPiR powstaje na koniec okresu, czyli w dacie sprzedaży (nie z wystawienia). "
            "Datę sprzedaży wybierz w kalendarzu, także gdy to dzień dzisiejszy."
        )
        formularz_naglowek.addRow("", self._checkbox_usluga_budowlana)
        formularz_naglowek.addRow("", self._checkbox_art19a_5pkt4)
        formularz_naglowek.addRow("", self._checkbox_art19a_ust3_4)
        formularz_naglowek.addRow("", self._checkbox_okresowa)
        formularz_naglowek.addRow("", self._checkbox_potwierdzenie_wywozu)
        # Okres rozliczeniowy usługi z art. 19a ust. 5 pkt 4 wpisuje użytkownik: program nie wyprowadza go z daty.
        self._pole_okres_od = QLineEdit()
        self._pole_okres_od.setPlaceholderText("RRRR-MM-DD")
        self._pole_okres_do = QLineEdit()
        self._pole_okres_do.setPlaceholderText("RRRR-MM-DD, również data sprzedaży")
        formularz_naglowek.addRow(
            napis_zawijany("Okres rozliczeniowy od (art. 19a ust. 3 i 4 albo ust. 5 pkt 4):"), self._pole_okres_od
        )
        formularz_naglowek.addRow("Okres rozliczeniowy do:", self._pole_okres_do)
        formularz_naglowek.addRow("Waluta faktury:", self._pole_waluta)
        formularz_naglowek.addRow("Kurs VAT (art. 31a ustawy o VAT):", pasek_kurs_vat)
        formularz_naglowek.addRow("Kurs KPiR (art. 11a ustawy o PIT):", pasek_kurs_pit)
        formularz_naglowek.addRow("Adres sprzedawcy, linia 1:", self._pole_sprzedawca_adres_l1)
        formularz_naglowek.addRow("Adres sprzedawcy, linia 2:", self._pole_sprzedawca_adres_l2)
        grupa_naglowek = QGroupBox("Dane faktury")
        grupa_naglowek.setLayout(formularz_naglowek)

        # --- pozycje ---
        self._tabela_pozycji = QTableWidget(0, len(_KOLUMNY_POZYCJI))
        self._tabela_pozycji.setHorizontalHeaderLabels(_KOLUMNY_POZYCJI)
        powloka.zastosuj_wyglad_tabeli(self._tabela_pozycji)
        # Dziewięć kolumn jest razem szerszych niż kreator, więc przewija się sama tabela, a nazwa ma stałą szerokość.
        # Kolumna rozciągana dostałaby tylko resztę miejsca, której tu nie ma.
        for kolumna, szerokosc in ((_INDEKS_NAZWA, 240), (_INDEKS_ILOSC, 70), (_INDEKS_JM, 70)):
            self._tabela_pozycji.setColumnWidth(kolumna, szerokosc)
        # Państwo konsumenta dla OSS to kraj nabywcy z nagłówka: osobnego pola nie ma, więc etykieta
        # nad tabelą pokazuje ten sam kod, który pójdzie do VIU-DO.
        self._etykieta_panstwa_oss = napis_zawijany()
        self._pole_kraj_nabywcy.textChanged.connect(self._odswiez_panstwo_oss)
        self._odswiez_panstwo_oss()
        self._pole_waluta.textChanged.connect(self._wyczysc_kursy)
        self._przycisk_dodaj_pozycje = QPushButton("Dodaj pozycję")
        self._przycisk_usun_pozycje = QPushButton("Usuń zaznaczoną pozycję")

        pasek_pozycji = QHBoxLayout()
        pasek_pozycji.addWidget(self._przycisk_dodaj_pozycje)
        pasek_pozycji.addWidget(self._przycisk_usun_pozycje)
        pasek_pozycji.addStretch()

        grupa_pozycje = QGroupBox("Pozycje faktury")
        uklad_pozycji = QVBoxLayout()
        uklad_pozycji.addLayout(pasek_pozycji)
        uklad_pozycji.addWidget(self._etykieta_panstwa_oss)
        uklad_pozycji.addWidget(self._tabela_pozycji)
        grupa_pozycje.setLayout(uklad_pozycji)

        # --- przyciski akcji ---
        # Stan 6 ścieżki wysyłki — zdanie zamiast okna błędu, patrz
        # `_ustaw_ksef_niedostepny` i docstring modułu. Puste na starcie i
        # przez cały czas, gdy połączenie z KSeF działa. Osobne od
        # `_etykieta_status` (ta niesie ulotne „Wysyłanie faktury do KSeF…",
        # kasowane przy każdym `_ustaw_zajety`) — komunikat o nierozstrzygniętej
        # wysyłce MUSI zostać na ekranie, bo mówi właścicielowi o otwartej
        # próbie w rejestrze urzędowym.
        self._etykieta_siec = QLabel()
        self._etykieta_siec.setWordWrap(True)
        self._etykieta_siec.setObjectName("kreator_ksef_niedostepny")
        self._etykieta_status = QLabel()
        self._etykieta_status.setObjectName("kreator_status")
        self._przycisk_wystaw = QPushButton("Wystaw fakturę")
        self._przycisk_wystaw.setDefault(True)
        self._przycisk_wystaw.setProperty("rola", "glowny")
        self._przycisk_anuluj = QPushButton("Anuluj")
        # Widoczny tylko, gdy szkic zastępuje fakturę odrzuconą (patrz `_pokaz_wznowienie`): zdejmuje to wskazanie.
        self._przycisk_odepnij = QPushButton("Odepnij od zastępowanej faktury")
        self._przycisk_odepnij.setObjectName("kreator_odepnij_zastepowana")
        self._przycisk_odepnij.setVisible(False)
        # Okno zdalne: po `WynikNierozstrzygniety` (zapis poszedł, odpowiedzi
        # brak) jedyną drogą dalej jest pytanie serwera o stan tego polecenia.
        self._przycisk_sprawdz_stan = QPushButton("Sprawdź stan polecenia")
        self._przycisk_sprawdz_stan.setObjectName("kreator_sprawdz_stan_polecenia")
        self._przycisk_sprawdz_stan.setVisible(False)
        #: `WynikNierozstrzygniety` ostatniej wysyłki, dopóki serwer nie
        #: potwierdzi, że polecenia nie wykonał.
        self._nierozstrzygniete: WynikNierozstrzygniety | None = None
        #: Identyfikator, z którym ponawiamy polecenie, którego serwer nie wykonał (`brak`). Zostaje, gdy nic nie
        #: zapisano albo wynik jest nieznany (brak odpowiedzi, kopia nieaktualna, zerwane połączenie z KSeF). Każda inna
        #: odpowiedź serwera zeruje go: jej wpis jest już w dzienniku, więc kolejne wysłanie dostałoby „już wykonane”.
        self._ponow_command_id: str | None = None

        pasek_akcji = QHBoxLayout()
        pasek_akcji.addWidget(self._etykieta_status)
        pasek_akcji.addStretch()
        pasek_akcji.addWidget(self._przycisk_sprawdz_stan)
        pasek_akcji.addWidget(self._przycisk_odepnij)
        pasek_akcji.addWidget(self._przycisk_anuluj)
        pasek_akcji.addWidget(self._przycisk_wystaw)

        # Formularz (kontrahent + nagłówek + tabela pozycji) idzie w
        # `QScrollArea`, a przyciski akcji zostają POZA nim — zawsze
        # widoczne, niezależnie od tego, ile treści jest wyżej (wzorzec
        # `screens/podatki.py`: bez przewijania formularz zgniata się
        # do nieczytelnej kaszy, gdy okno jest niższe niż suma sekcji;
        # zmierzone tu wprost — `minimumSizeHint` bez przewijania wymuszał
        # 920×1014 przy `resize(760, 640)`/`resize(920, 640)`, więc na
        # ekranie ≤820 px wysokości przyciski „Anuluj"/„Wystaw fakturę"
        # wychodziły poza okno, a ostatni wiersz tabeli pozycji był ucięty).
        przewijanie = QScrollArea()
        przewijanie.setWidgetResizable(True)
        przewijanie.setFrameShape(QScrollArea.Shape.NoFrame)
        # `QScrollArea` z `widgetResizable=True` bierze swój `sizeHint` z
        # zawartości — im więcej pozycji faktury, tym wyższy `sizeHint`
        # przewijania, i ten wzrost ciągnąłby za sobą minimalny rozmiar
        # CAŁEGO dialogu (dokładnie ten sam mechanizm co). `Ignored` w
        # pionie każe layoutowi liczyć rozmiar wg `minimumSizeHint` (mały,
        # stały), nie wg zawartości — przewijanie ma sens tylko wtedy.
        przewijanie.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Ignored)
        self._wnetrze = QWidget()
        uklad_wnetrza = QVBoxLayout(self._wnetrze)
        uklad_wnetrza.setContentsMargins(0, 0, 0, 0)
        uklad_wnetrza.addWidget(self._banner_wznowienie)
        uklad_wnetrza.addWidget(grupa_kontrahent)
        uklad_wnetrza.addWidget(grupa_naglowek)
        uklad_wnetrza.addWidget(grupa_pozycje)
        uklad_wnetrza.addWidget(self._etykieta_siec)
        przewijanie.setWidget(self._wnetrze)

        uklad = QVBoxLayout(self)
        uklad.addWidget(przewijanie)
        uklad.addLayout(pasek_akcji)

        self._przycisk_sprawdz_nip.clicked.connect(self._sprawdz_nip)
        self._pole_nip.textChanged.connect(self._nip_zmieniony)
        self._przycisk_dodaj_pozycje.clicked.connect(self._dodaj_pozycje)
        self._przycisk_usun_pozycje.clicked.connect(self._usun_pozycje)
        self._przycisk_wystaw.clicked.connect(self._wystaw)
        self._przycisk_odepnij.clicked.connect(self._odepnij_zastepowana)
        self._przycisk_anuluj.clicked.connect(self.reject)
        self._przycisk_sprawdz_stan.clicked.connect(self._sprawdz_stan_polecenia)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        if isinstance(self._watek, WatekZdalny):
            self._watek.stan_polecenia.connect(self._stan_polecenia_gotowy)
            self._watek.stan_polecenia_blad.connect(self._stan_polecenia_blad)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_SZKIC, self._blad)
        router.zarejestruj(_POL_ODEPNIJ, self._blad)
        router.zarejestruj(_POL_SPRAWDZ_NIP, self._blad)
        router.zarejestruj(_POL_WYSTAW, self._blad)
        router.zarejestruj(_POL_ODRZUCONE, self._blad)
        router.zarejestruj(_POL_OSTRZEZENIE_RACHUNKU, self._blad_odczytu_rachunku)
        router.zarejestruj(_POL_WPIS_WYSTAWIENIA, self._blad_odczytu_wystawienia)
        router.zarejestruj(_POL_WPIS_ODRZUCENIA, self._blad_odczytu_odrzucenia)
        # Kreator to dialog o życiu krótszym niż aplikacja — otwierany i
        # zamykany wielokrotnie w tej samej sesji
        # (`EkranFakturySprzedazy._otworz_kreator`) z tymi samymi trzema
        # stałymi `_POL_*`. Bez wyrejestrowania przy zamknięciu ponowne
        # otwarcie próbowałoby zarejestrować te same id drugi raz
        # (`RouterBledow.zarejestruj` rzuciłby `ValueError`), a spóźniony
        # wynik polecenia sprzed zamknięcia trafiłby do usuniętego już
        # dialogu zamiast do odbiorcy domyślnego.
        self.finished.connect(self._wyrejestruj_bledy)

        self._dodaj_pozycje()  # pierwsza pozycja od razu, żeby formularz nie był pusty
        self._pole_nip.setFocus()

        self._kontekst.wyslij(
            self._watek, _POL_SZKIC, polecenia.pobierz_szkic_do_wznowienia, self._rok
        )
        # Dopiero po podłączeniu wyniku i zarejestrowaniu routera: wątek nie zgubi odpowiedzi na listę odrzuconych.
        self._odswiez_odrzucone()

    # --- pozycje: budowa wiersza tabeli ---

    def _dodaj_pozycje(self) -> None:
        wiersz = self._tabela_pozycji.rowCount()
        self._tabela_pozycji.insertRow(wiersz)
        self._tabela_pozycji.setItem(wiersz, _INDEKS_NAZWA, QTableWidgetItem(""))
        self._tabela_pozycji.setItem(wiersz, _INDEKS_ILOSC, QTableWidgetItem("1"))
        self._tabela_pozycji.setItem(wiersz, _INDEKS_JM, QTableWidgetItem("szt"))
        self._tabela_pozycji.setItem(wiersz, _INDEKS_CENA, QTableWidgetItem("0,00"))

        combo_stawka = QComboBox()
        combo_stawka.addItems(list(STAWKI_DOPUSZCZONE))
        # Brak stawki z góry: stawka VAT trafia do KSeF, a program jej nie zgaduje. Pusty wybór odmawia
        # przy podsumowaniu (`DaneFaktury.__post_init__`), a wiersz niedotknięty jest pomijany.
        combo_stawka.setCurrentIndex(-1)
        self._tabela_pozycji.setCellWidget(wiersz, _INDEKS_STAWKA, combo_stawka)
        self._poszerz_kolumne(_INDEKS_STAWKA, combo_stawka)

        checkbox_zal15 = QCheckBox()
        combo_towar = QComboBox()
        combo_towar.addItem("nie podano", "")
        combo_towar.addItem("towar", "towar")
        combo_towar.addItem("usługa", "usluga")
        opakowanie = _OpakowanieZaznaczenia(checkbox_zal15, combo_towar)
        uklad_checkbox = QHBoxLayout(opakowanie)
        uklad_checkbox.addWidget(checkbox_zal15)
        uklad_checkbox.addWidget(combo_towar)
        uklad_checkbox.setAlignment(checkbox_zal15, Qt.AlignmentFlag.AlignCenter)
        uklad_checkbox.setContentsMargins(0, 0, 0, 0)
        self._tabela_pozycji.setCellWidget(wiersz, _INDEKS_ZAL15, opakowanie)
        self._poszerz_kolumne(_INDEKS_ZAL15, opakowanie)

        # Oznaczenie OSS startuje puste: rodzaj i stawka państwa to wybór człowieka, nie wartość domyślna.
        combo_oss = QComboBox()
        for rodzaj in _RODZAJE_OSS_OKNA:
            combo_oss.addItem(rodzaj or "wybierz", rodzaj)
        self._tabela_pozycji.setCellWidget(wiersz, _INDEKS_OSS_RODZAJ, combo_oss)
        self._poszerz_kolumne(_INDEKS_OSS_RODZAJ, combo_oss)
        self._tabela_pozycji.setItem(wiersz, _INDEKS_OSS_STAWKA, QTableWidgetItem(""))
        self._tabela_pozycji.setItem(wiersz, _INDEKS_OSS_ZRODLO, QTableWidgetItem(""))

    def _odswiez_odrzucone(self) -> None:
        """Ładuje listę odrzuconych FV do zastąpienia w wątku bazy, tak jak pozostałe odczyty kreatora."""
        self._kontekst.wyslij(self._watek, _POL_ODRZUCONE, polecenia.pobierz_odrzucone_faktury)

    def _pokaz_odrzucone(self, odrzucone) -> None:
        self._combo_zastepuje.clear()
        self._combo_zastepuje.addItem("Nie zastępuje żadnej", None)
        for o in odrzucone:
            if o.seria == "FV" and o.do_zalatwienia:
                self._combo_zastepuje.addItem(
                    f"{o.numer} ({o.nabywca_nazwa or 'bez nazwy'}, {o.brutto or '-'} zł)",
                    (o.faktura_id, o.numer),
                )

    def _numer_zastepowanej(self) -> str | None:
        """Numer odrzuconej faktury z wybranej pozycji listy, do potwierdzenia wysyłki; brak wyboru to `None`."""
        wybrane = self._combo_zastepuje.currentData()
        return None if wybrane is None else str(wybrane[1])

    def _zastepuje_fakture_id(self) -> int | None:
        """Id odrzuconej faktury z listy; brak wyboru to `None`, nie wartość domyślna."""
        wybrane = self._combo_zastepuje.currentData()
        return None if wybrane is None else int(wybrane[0])

    def _odswiez_panstwo_oss(self) -> None:
        kod = self._pole_kraj_nabywcy.text().strip() or "nie podano"
        self._etykieta_panstwa_oss.setText(
            f"Państwo konsumenta w pozycjach OSS: {kod} (kraj nabywcy z nagłówka)."
        )

    def _poszerz_kolumne(self, kolumna: int, widget: QWidget) -> None:
        """Kolumna z listą rozwijaną mieści ją całą, ze strzałką.

        Komórka oddaje widgetowi szerokość kolumny pomniejszoną o poziomy
        odstęp z arkusza (`QTableView::item { padding: 0 {ODSTEP_M}px }` w
        `styl.qss`), a domyślne 100 px kolumny było po tym węższe niż
        `sizeHint` listy z arkuszem: pole tekstu ucinało stawkę („23”, „zw”).
        Kolumna tylko rośnie, nigdy się nie zwęża."""
        potrzebna = widget.sizeHint().width() + 2 * styl.ODSTEP_M
        if self._tabela_pozycji.columnWidth(kolumna) < potrzebna:
            self._tabela_pozycji.setColumnWidth(kolumna, potrzebna)

    def _usun_pozycje(self) -> None:
        wiersz = self._tabela_pozycji.currentRow()
        if wiersz >= 0:
            self._tabela_pozycji.removeRow(wiersz)

    def _wstaw_wiersz_pozycji(
        self,
        nazwa: str,
        ilosc: str,
        jm: str,
        cena_netto: str,
        stawka_vat: str,
        zalacznik_15: bool,
        towar_zal15: bool | None,
        oss: OssPozycja | None,
    ) -> None:
        self._dodaj_pozycje()
        wiersz = self._tabela_pozycji.rowCount() - 1
        # `_dodaj_pozycje` wyżej ustawia QTableWidgetItem dla wszystkich
        # czterech kolumn tekstowych TEGO wiersza w tym samym wywołaniu —
        # `.item` nie może tu zwrócić None, mimo że stuby PySide6 widzą
        # ogólny zwracany typ `QTableWidgetItem | None` (bo komórka MOGŁABY
        # być pusta — tu akurat nigdy nie jest).
        item_nazwa = self._tabela_pozycji.item(wiersz, _INDEKS_NAZWA)
        item_ilosc = self._tabela_pozycji.item(wiersz, _INDEKS_ILOSC)
        item_jm = self._tabela_pozycji.item(wiersz, _INDEKS_JM)
        item_cena = self._tabela_pozycji.item(wiersz, _INDEKS_CENA)
        assert item_nazwa is not None
        assert item_ilosc is not None
        assert item_jm is not None
        assert item_cena is not None
        item_nazwa.setText(nazwa)
        item_ilosc.setText(ilosc)
        item_jm.setText(jm)
        item_cena.setText(cena_netto)
        # `cellWidget` zwraca w stubach gołe `QWidget` niezależnie od tego,
        # co naprawdę ustawiono przez `setCellWidget` — zwężenie do
        # rzeczywistego typu widgetu wstawionego w `_dodaj_pozycje`.
        combo = cast(QComboBox, self._tabela_pozycji.cellWidget(wiersz, _INDEKS_STAWKA))
        combo.setCurrentText(stawka_vat)
        opakowanie = cast(
            _OpakowanieZaznaczenia, self._tabela_pozycji.cellWidget(wiersz, _INDEKS_ZAL15)
        )
        opakowanie.checkbox.setChecked(zalacznik_15)
        opakowanie.towar.setCurrentIndex({None: 0, True: 1, False: 2}[towar_zal15])
        # Wznowienie szkicu przywraca oznaczenie OSS, bo bez niego wiersz wyszedłby jako poza OSS.
        item_oss_stawka = self._tabela_pozycji.item(wiersz, _INDEKS_OSS_STAWKA)
        item_oss_zrodlo = self._tabela_pozycji.item(wiersz, _INDEKS_OSS_ZRODLO)
        assert item_oss_stawka is not None
        assert item_oss_zrodlo is not None
        combo_oss = cast(QComboBox, self._tabela_pozycji.cellWidget(wiersz, _INDEKS_OSS_RODZAJ))
        if oss is None:
            combo_oss.setCurrentIndex(0)
            return
        combo_oss.setCurrentIndex(_RODZAJE_OSS_OKNA.index(oss.rodzaj))
        if oss.stawka_panstwa is not None:
            item_oss_stawka.setText(str(oss.stawka_panstwa).replace(".", ","))
        if oss.zrodlo is not None:
            item_oss_zrodlo.setText(oss.zrodlo)

    def _zbierz_pozycje(self) -> tuple[PozycjaFaktury, ...]:
        """Wiersze tabeli jako napisy -> pozycje, przez funkcję wspólną
        (`klienci.formularze_faktury`): okno niczego nie parsuje ani
        nie konstruuje samo. Wiersze całkiem nietknięte są pomijane;
        wiersz z ceną i bez nazwy jest odmową. Odmowa:
        `BladFormularzaFakturyError`."""
        return pozycje_z_wierszy(self._zbierz_wiersze(), pomijaj_puste=True)

    def _zbierz_wiersze(self) -> list[WierszPozycji]:
        """Wiersze tabeli jako napisy, bez walidacji (walidacja to
        `pozycje_z_wierszy`: lokalnie w oknie albo na serwerze)."""
        wiersze: list[WierszPozycji] = []
        for wiersz in range(self._tabela_pozycji.rowCount()):
            # Jedyne miejsce dodające wiersze to `_dodaj_pozycje` (wołane
            # też przez `_wstaw_wiersz_pozycji`) — ustawia QTableWidgetItem
            # dla wszystkich czterech kolumn tekstowych od razu przy
            # wstawieniu wiersza, więc żaden z poniższych `.item` nie
            # zwraca tu None.
            item_nazwa = self._tabela_pozycji.item(wiersz, _INDEKS_NAZWA)
            item_ilosc = self._tabela_pozycji.item(wiersz, _INDEKS_ILOSC)
            item_jm = self._tabela_pozycji.item(wiersz, _INDEKS_JM)
            item_cena = self._tabela_pozycji.item(wiersz, _INDEKS_CENA)
            assert item_nazwa is not None
            assert item_ilosc is not None
            assert item_jm is not None
            assert item_cena is not None
            # Zwężenie z gołego `QWidget` zwracanego przez stuby `cellWidget`
            # do rzeczywistego typu widgetu wstawionego w `_dodaj_pozycje`.
            combo = cast(QComboBox, self._tabela_pozycji.cellWidget(wiersz, _INDEKS_STAWKA))
            opakowanie = cast(
                _OpakowanieZaznaczenia, self._tabela_pozycji.cellWidget(wiersz, _INDEKS_ZAL15)
            )
            combo_oss = cast(QComboBox, self._tabela_pozycji.cellWidget(wiersz, _INDEKS_OSS_RODZAJ))
            item_oss_stawka = self._tabela_pozycji.item(wiersz, _INDEKS_OSS_STAWKA)
            item_oss_zrodlo = self._tabela_pozycji.item(wiersz, _INDEKS_OSS_ZRODLO)
            assert item_oss_stawka is not None
            assert item_oss_zrodlo is not None
            wiersze.append(
                WierszPozycji(
                    nazwa=item_nazwa.text(),
                    ilosc=item_ilosc.text(),
                    jm=item_jm.text(),
                    cena_netto=item_cena.text(),
                    stawka_vat=combo.currentText(),
                    zalacznik_15=opakowanie.checkbox.isChecked(),
                    towar_zal15=opakowanie.towar.currentData() or None,
                    oss_rodzaj=combo_oss.currentData() or "",
                    oss_stawka_panstwa=item_oss_stawka.text(),
                    oss_zrodlo_stawki=item_oss_zrodlo.text(),
                )
            )
        return wiersze

    def _przygotuj_dane(
        self, nip: str, pozycje: tuple[PozycjaFaktury, ...]
    ) -> Callable[[str], DaneFaktury]:
        """Nagłówek formularza -> `zbuduj_dane(numer)` przez funkcję wspólną.
        Rzuca `BladFormularzaFakturyError` PRZED rezerwacją numeru."""
        sprzedawca_nip, sprzedawca_nazwa = sprzedawca_z_konfiguracji(self._cfg)
        return przygotuj_dane_faktury(
            PolaFaktury(
                data_wystawienia=_data_z_pola(self._data_wystawienia),
                data_sprzedazy=self._data_sprzedazy_zlecenia(),
                miejsce_wystawienia=self._pole_miejsce.text(),
                sprzedawca_nip=sprzedawca_nip,
                sprzedawca_nazwa=sprzedawca_nazwa,
                sprzedawca_adres_l1=self._pole_sprzedawca_adres_l1.text(),
                sprzedawca_adres_l2=self._pole_sprzedawca_adres_l2.text(),
                nabywca_nip=nip,
                nabywca_nazwa=self._pole_nazwa.text(),
                nabywca_adres_l1=self._pole_adres_l1.text(),
                nabywca_adres_l2=self._pole_adres_l2.text(),
                tryb_vat=self._combo_tryb_vat.currentText(),
                usluga_budowlana=self._checkbox_usluga_budowlana.isChecked(),
                usluga_art19a_5pkt4=self._checkbox_art19a_5pkt4.isChecked(),
                usluga_okresowa=self._checkbox_okresowa.isChecked(),
                usluga_art19a_ust3_4=self._checkbox_art19a_ust3_4.isChecked(),
                potwierdzenie_wywozu=self._checkbox_potwierdzenie_wywozu.isChecked(),
                okres_od=self._pole_okres_od.text().strip(),
                okres_do=self._pole_okres_do.text().strip(),
                termin_platnosci=self._termin_wybrany(),
                waluta=self._pole_waluta.text().strip(),
                nabywca_kod_kraju=self._pole_kraj_nabywcy.text().strip(),
                nabywca_rodzaj_id=self._combo_rodzaj_id.currentText(),
                kurs_vat=self._pole_kurs_vat.text(),
                tabela_vat=self._pole_tabela_vat.text(),
                data_publikacji_vat=self._pole_data_kursu_vat.text(),
                kurs_pit=self._pole_kurs_pit.text(),
                tabela_pit=self._pole_tabela_pit.text(),
                data_publikacji_pit=self._pole_data_kursu_pit.text(),
                nabywca_rozlicza_podatek=self._combo_rozlicza_podatek.currentText(),
                vat_ue_posrednik=self._combo_posrednik.currentText(),
                vat_ue_ostatni=self._pole_vat_ue_ostatni.text(),
                jst=self._combo_jst.currentText(),
                jst_nip=self._pole_jst_nip.text(),
                jst_nazwa=self._pole_jst_nazwa.text(),
                gv=self._combo_gv.currentText(),
                gv_nip=self._pole_gv_nip.text(),
                gv_nazwa=self._pole_gv_nazwa.text(),
                faktura_do_paragonu=self._checkbox_fp.isChecked(),
                zwolnienie_sme_kraj=self._pole_zwolnienie_sme.text().strip(),
            ),
            pozycje,
            rok_rozpoczecia_dzialalnosci=lambda: self._cfg.data_rozpoczecia.year,
        )

    # --- odpięcie wskazania zastępowania ---

    def _odepnij_zastepowana(self) -> None:
        self._ustaw_zajety(True, "Odpinanie szkicu od zastępowanej faktury…")
        self._kontekst.wyslij(
            self._watek,
            _POL_ODEPNIJ,
            polecenia.odepnij_zastepowana_od_szkicu,
            rok=self._rok,
            seria="FV",
        )

    def _pokaz_odpiecie(self, wynik) -> None:
        self._ustaw_zajety(False)
        # Szkic nie jest czytany ponownie: wpisane w formularzu pola zostają takie, jakie są.
        self._przycisk_odepnij.setVisible(False)
        # Baner zostaje z tym, co wiadomo o szkicu, bez zdania o zastępowaniu: wskazania już nie ma.
        self._banner_wznowienie.setText(self._baner_bez_zastepowania)
        QMessageBox.information(
            self,
            "Odpięto od szkicu",
            f"Szkic {wynik.szkic_numer} nie zastępuje już faktury {wynik.odpieta_od_numeru}. "
            "Numer zostaje. Wystaw fakturę teraz, a program dokończy szkic.",
        )

    # --- wznowienie szkicu ---

    def _tekst_wznowienia(self, szkic, *, zastepuje: bool) -> str:
        """Baner wznowienia. Zdanie o zastępowanej fakturze tylko przy `zastepuje`: po odpięciu wskazania już nie ma."""
        return (
            f"WZNOWIENIE: istnieje przerwana faktura {szkic.numer} — poprzednia próba "
            "wystawienia nie została dokończona. Numer zostanie zachowany, gdy wystawisz "
            "fakturę teraz. Dane poniżej wypełniono treścią przerwanego szkicu — sprawdź "
            "je przed wysyłką, w szczególności znaczniki „Zał. 15”, które nigdy nie są "
            "domyślne."
            + (
                " Szkic sprzed zapisu tych pól: miejsce wystawienia, termin płatności, rozliczenie VAT UE, "
                "VAT UE ostatni i zwolnienie SME trzeba wpisać ponownie."
                if szkic.miejsce_wystawienia is None
                else ""
            )
            + (
                f" Szkic zastępuje fakturę {szkic.zastepuje_numer} (nabywca "
                f"{szkic.zastepuje_nabywca_nazwa or 'bez nazwy'}). Wystaw dla tego samego nabywcy, a dla innego "
                "odepnij szkic od tej faktury przyciskiem „Odepnij od zastępowanej faktury”."
                if zastepuje and szkic.zastepuje_numer is not None
                else ""
            )
            + " GTU i TP nie są zapisane w szkicu: zaznacz je ponownie."
        )

    def _pokaz_wznowienie(self, szkic) -> None:
        if szkic is None:
            self._przycisk_odepnij.setVisible(False)
            return
        self._numer_wznawiany = szkic.numer
        self._baner_bez_zastepowania = self._tekst_wznowienia(szkic, zastepuje=False)
        self._banner_wznowienie.setText(self._tekst_wznowienia(szkic, zastepuje=True))
        self._banner_wznowienie.setVisible(True)
        self._przycisk_odepnij.setVisible(szkic.zastepuje_numer is not None)

        # Przed wpisaniem NIP-u: zapis w `_nip_zmieniony` musi widzieć, że NIP jest ze szkicu.
        if szkic.nabywca_nip and szkic.nabywca_nazwa:
            self._nabywca_szkicu = (szkic.nabywca_nip, szkic.nabywca_nazwa, szkic.nabywca_adres_l1)
        if szkic.nabywca_nip:
            self._pole_nip.setText(szkic.nabywca_nip)
        if szkic.nabywca_nazwa:
            self._pole_nazwa.setText(szkic.nabywca_nazwa)
        self._pole_adres_l1.setText(szkic.nabywca_adres_l1)
        self._pole_adres_l2.setText(szkic.nabywca_adres_l2)
        if szkic.tryb_vat:
            self._combo_tryb_vat.setCurrentText(szkic.tryb_vat)
        if szkic.data_wystawienia:
            self._data_wystawienia.setDate(QDate.fromString(szkic.data_wystawienia, "yyyy-MM-dd"))
        if szkic.data_sprzedazy:
            self._data_sprzedazy.setDate(QDate.fromString(szkic.data_sprzedazy, "yyyy-MM-dd"))
            self._data_sprzedazy_ustawiona = True
        if szkic.waluta:
            self._pole_waluta.setText(szkic.waluta)
        if szkic.nabywca_kod_kraju:
            self._pole_kraj_nabywcy.setText(szkic.nabywca_kod_kraju)
        if szkic.nabywca_rodzaj_id:
            self._combo_rodzaj_id.setCurrentText(szkic.nabywca_rodzaj_id)
        self._checkbox_usluga_budowlana.setChecked(szkic.usluga_budowlana)
        self._checkbox_art19a_5pkt4.setChecked(szkic.usluga_art19a_5pkt4)
        self._checkbox_okresowa.setChecked(szkic.usluga_okresowa)
        self._checkbox_art19a_ust3_4.setChecked(szkic.usluga_art19a_ust3_4)
        # Zawsze z szkicu: bez tego wczytanie szkicu zostawia potwierdzenie z poprzedniej faktury.
        self._checkbox_potwierdzenie_wywozu.setChecked(szkic.potwierdzenie_wywozu)
        self._pole_okres_od.setText(szkic.okres_od or "")
        self._pole_okres_do.setText(szkic.okres_do or "")
        self._checkbox_fp.setChecked(szkic.faktura_do_paragonu)
        self._pole_miejsce.setText(szkic.miejsce_wystawienia or "")
        if szkic.termin_platnosci:
            self._termin_platnosci.setDate(QDate.fromString(szkic.termin_platnosci, "yyyy-MM-dd"))
        if szkic.nabywca_rozlicza_podatek:
            self._combo_rozlicza_podatek.setCurrentText(szkic.nabywca_rozlicza_podatek)
        self._pole_vat_ue_ostatni.setText(szkic.vat_ue_ostatni or "")
        self._pole_zwolnienie_sme.setText(szkic.zwolnienie_sme_kraj or "")
        if szkic.tryb_wystawienia:
            indeks_trybu = self._combo_tryb_wystawienia.findData(szkic.tryb_wystawienia)
            if indeks_trybu >= 0:
                self._combo_tryb_wystawienia.setCurrentIndex(indeks_trybu)
        if any(p.stawka_vat == "0 WDT" for p in szkic.pozycje):
            self._combo_posrednik.setCurrentText("tak" if szkic.vat_ue_posrednik else "nie")

        if szkic.pozycje:
            self._tabela_pozycji.setRowCount(0)
            for pozycja in szkic.pozycje:
                self._wstaw_wiersz_pozycji(
                    pozycja.nazwa,
                    str(pozycja.ilosc).replace(".", ","),
                    pozycja.jm,
                    str(pozycja.cena_netto).replace(".", ","),
                    pozycja.stawka_vat,
                    pozycja.zalacznik_15,
                    pozycja.towar_zal15,
                    pozycja.oss,
                )

    # --- sprawdzenie NIP ---

    def _sprawdz_nip(self) -> None:
        nip = self._pole_nip.text().strip()
        if not nip:
            self._etykieta_weryfikacji.setText("Podaj NIP przed sprawdzeniem.")
            return
        # Status nabywcy liczy się na dzień sprzedaży (art. 21 ust. 1 pkt 1 i 2 ustawy o VAT), więc
        # sprawdza się dzień z pola „Data sprzedaży”, jak w `kontrahenci sprawdz NIP --data`. Wykaz nie podaje
        # stanu na dzień przyszły, więc dla takiej daty nie pyta i mówi, kiedy sprawdzić.
        dzien = _data_z_pola(self._data_sprzedazy)
        if dzien > date.today():
            self._etykieta_weryfikacji.setText(
                f"Data sprzedaży {dzien.isoformat()} jest w przyszłości: wykaz nie podaje stanu na ten dzień, "
                "więc NIP sprawdź w dniu dostawy."
            )
            return
        self._nip_sprawdzany = nip
        self._ustaw_zajety(True, "Sprawdzanie kontrahenta na białej liście VAT…")
        self._kontekst.wyslij(
            self._watek,
            _POL_SPRAWDZ_NIP,
            polecenia.sprawdz_kontrahenta,
            nip,
            dzien,
            opis=f"Sprawdzenie kontrahenta {nip} na białej liście VAT na {dzien.isoformat()}",
            client=self._http,
        )

    # --- wystawienie ---

    def _nip_zmieniony(self, _tekst: str) -> None:
        # Nazwa i adres z wykazu dotyczą poprzedniego NIP-u. Zdejmujemy je tylko wtedy, gdy nadal są takie, jakie
        # wstawił wykaz, więc dane wpisane przez człowieka zostają.
        if self._nazwa_z_wykazu is not None and self._pole_nazwa.text() == self._nazwa_z_wykazu:
            self._pole_nazwa.clear()
        if self._adres_z_wykazu is not None and self._pole_adres_l1.text() == self._adres_z_wykazu:
            self._pole_adres_l1.clear()
        self._nazwa_z_wykazu = None
        self._adres_z_wykazu = None
        self._etykieta_weryfikacji.setText(_ZDANIE_NIESPRAWDZONY)
        self._dopisz_ostrzezenie_nabywcy_szkicu()

    def _dopisz_ostrzezenie_nabywcy_szkicu(self) -> None:
        """NIP w formularzu jest inny niż NIP szkicu, a nazwa i adres nadal są ze szkicu: etykieta może to
        powiedzieć. Pol nie rusza, bo to dane, które właściciel wczytał ze szkicu."""
        if self._nabywca_szkicu is None:
            return
        nip, nazwa, adres_l1 = self._nabywca_szkicu
        if self._pole_nip.text().strip() == nip:
            return
        if self._pole_nazwa.text() != nazwa or self._pole_adres_l1.text() != adres_l1:
            return
        self._etykieta_weryfikacji.setText(
            self._etykieta_weryfikacji.text() + f"\nNazwa i adres pochodzą ze szkicu dla NIP {nip}, sprawdź je"
        )

    def _data_sprzedazy_zmieniona(self, _nowa: QDate) -> None:
        self._data_sprzedazy_ustawiona = True

    def _data_sprzedazy_zlecenia(self) -> date | None:
        """Data sprzedaży do formularza. Usługa okresowa bez daty ustawionej przez właściciela to `None`:
        formularz odmawia przed numerem (ta sama reguła co CLI). Zwykła faktura bierze datę z pola jak dotąd."""
        if self._checkbox_okresowa.isChecked() and not self._data_sprzedazy_ustawiona:
            return None
        return _data_z_pola(self._data_sprzedazy)

    def _termin_wybrany(self) -> date | None:
        """Termin płatności z formularza albo `None`, gdy pole nie ma wyboru (jak `--termin` w CLI)."""
        return self._termin_platnosci.wartosc()

    def _wystaw(self) -> None:
        nip = self._pole_nip.text().strip()
        bez_id = self._combo_rodzaj_id.currentText() == "brak_id"
        if not nip and not bez_id:
            QMessageBox.warning(self, "Brak danych", "Podaj NIP nabywcy albo wybierz rodzaj „brak_id”.")
            return
        if not self._pole_nazwa.text().strip():
            QMessageBox.warning(self, "Brak danych", "Podaj nazwę nabywcy.")
            return
        if not self._pole_miejsce.text().strip():
            QMessageBox.warning(self, "Brak danych", "Podaj miejsce wystawienia.")
            return
        if self._ksiegi_handlowe and self._termin_wybrany() is None:
            # Blokada wysyłki, nie podstawienie daty: kompozycja toru
            # ksiąg (`wystaw_zadekretuj_i_zasil_rejestr`) zakłada
            # rozrachunek z odbiorcą i bez terminu ODMÓWI
            # (`KonfiguracjaError`) — ale dopiero PO wysłaniu
            # faktury do KSeF, czego się nie cofa. Pytanie musi paść
            # przed wysyłką, tak samo jak `--termin` w wierszu poleceń
            # jest sprawdzany przed otwarciem połączenia.
            QMessageBox.warning(
                self,
                "Brak terminu płatności",
                "Faktura sprzedaży w księgach rachunkowych wymaga TERMINU "
                "PŁATNOŚCI — to on wyznacza wymagalność rozrachunku "
                "z odbiorcą, a program go nie zgaduje.\n"
                "Wypełnij pole „Termin płatności” w danych faktury.",
            )
            return

        try:
            pozycje = self._zbierz_pozycje()
            # Sprawdzenie nagłówka PRZED oknem potwierdzenia i przed
            # rezerwacją numeru (wynik niepotrzebny, liczy się odmowa).
            zbuduj_dane = self._przygotuj_dane(nip, pozycje)
        except BladFormularzaFakturyError as e:
            if e.pole == "pozycje":
                QMessageBox.warning(self, "Brak pozycji", e.komunikat)
            else:
                QMessageBox.warning(self, "Nieprawidłowe dane faktury", str(e))
            return

        try:
            waluta = self._pole_waluta.text().strip().upper() or "PLN"
            dane_podgladu = zbuduj_dane("(przed numeracją)")
            dane_waluty = None if waluta == "PLN" else dane_podgladu
            kurs = None if dane_waluty is None else dane_waluty.kurs
            sumy = podsumuj_pozycje(
                pozycje,
                _data_z_pola(self._data_sprzedazy),
                nabywca_podatnik=dane_podgladu.nabywca.czy_podatnik,
                kurs=None if kurs is None else kurs.kurs,
            )
            rownowartosc = (
                None if dane_waluty is None else (dane_waluty.netto_pln, dane_waluty.vat_pln, dane_waluty.brutto_pln)
            )
        except (ValueError, PodatkiError) as e:
            QMessageBox.warning(self, "Błąd pozycji", str(e))
            return

        srodowisko = self._stan.ksef_srodowisko

        def pokaz_potwierdzenie(ostrzezenie_rachunku: str | None, brak_odczytu_rachunku: str | None) -> None:
            self._ustaw_zajety(False)
            dialog = PotwierdzenieWysylkiDialog(
                self._pole_nazwa.text().strip(),
                nip,
                sumy,
                srodowisko,
                parent=self,
                waluta=waluta,
                tryb_vat=self._combo_tryb_vat.currentText(),
                tryb=self._tryb_wystawienia(),
                rownowartosc_zl=rownowartosc,
                ostrzezenie_rachunku=ostrzezenie_rachunku,
                brak_odczytu_rachunku=brak_odczytu_rachunku,
                zastepuje_numer=self._numer_zastepowanej(),
            )
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return

            self._wyslij(nip, pozycje, potwierdzono_9a=False)

        # Ostrzeżenie o walucie rachunku czyta wątek roboczy, bo połączenie z bazą jest tylko tam. Pytanie o wysyłkę
        # pokazuje się dopiero po odpowiedzi, z ostrzeżeniem albo z informacją, że go nie sprawdzono.
        self._po_odczycie_rachunku = pokaz_potwierdzenie
        self._ustaw_zajety(True, "Sprawdzam rachunek firmy przed wysyłką…")
        self._kontekst.wyslij(
            self._watek,
            _POL_OSTRZEZENIE_RACHUNKU,
            polecenia.podsumuj_fakture_z_formularza,
            nabywca_nip=nip,
            pola=self._pola_naglowka(),
            pozycje=[dataclasses.asdict(wiersz) for wiersz in self._zbierz_wiersze()],
            opis="Sprawdzenie waluty rachunku firmy przed wysyłką faktury",
        )

    def _pokaz_ostrzezenie_rachunku(self, wynik) -> None:
        """Odczyt rachunku wrócił: pytanie o wysyłkę niesie ostrzeżenie z tej odpowiedzi."""
        dokoncz, self._po_odczycie_rachunku = self._po_odczycie_rachunku, None
        if dokoncz is not None:
            dokoncz(wynik.ostrzezenie_rachunku, None)

    def _blad_odczytu_rachunku(self, _id_polecenia: object, wyjatek: BaseException) -> None:
        """Odmowa domenowa podsumowania idzie jak każda odmowa domeny i nie otwiera pytania o wysyłkę: zapis i tak by
        odmówił. Awaria odczytu (cokolwiek poza domeną) zostawia pytanie, które mówi wprost, że waluty nie sprawdzono."""
        dokoncz, self._po_odczycie_rachunku = self._po_odczycie_rachunku, None
        if isinstance(wyjatek, BladProgramuError):
            self._ustaw_zajety(False)
            pokaz_blad_domenowy(self, wyjatek)
            return
        if dokoncz is not None:
            dokoncz(None, str(wyjatek))

    def _wyslij(self, nip: str, pozycje: tuple[PozycjaFaktury, ...], *, potwierdzono_9a: bool) -> None:
        termin_platnosci = self._termin_wybrany()
        if self._watek.tryb_zdalny:
            zlecenie = self._zlecenie_zdalne(nip, termin_platnosci)
        else:
            zlecenie_lokalne = self._zlecenie_lokalne(nip, pozycje, termin_platnosci)
            if zlecenie_lokalne is None:
                return
            zlecenie = zlecenie_lokalne
        self._ostatnia_wysylka = zlecenie
        # Nie zużywamy id przy wysyłce: nieudana próba mogła mimo to dotrzeć do serwera, a nowy id zdubluje fakturę.
        self._wyslij_ostatnia(potwierdzono_9a=potwierdzono_9a, command_id=self._ponow_command_id)

    def _wyslij_ostatnia(
        self, *, potwierdzono_9a: bool, command_id: str | None = None,
        potwierdzono_przesuniecie_progu_oss: bool = False,
    ) -> None:
        """Wysyła zlecenie zapamiętane przy potwierdzeniu. Ponowienie po modalu 9a albo modalu progu OSS idzie
        dokładnie tymi danymi, które właściciel widział w potwierdzeniu, a nie tym, co
        formularz ma w chwili zatwierdzenia modalu: pola są edytowalne przez całą wysyłkę.
        `command_id` nie należy do zlecenia: niesie go ponowienie po `brak` (i kolejne próby tej wysyłki). Po każdej
        odmowie, która wpisała to id do dziennika, ponowienie (także po modalu 9a) dostaje nowy."""
        zlecenie = self._ostatnia_wysylka
        assert zlecenie is not None
        self._ustaw_zajety(True, "Wysyłanie faktury do KSeF…")
        self._ustaw_wysylke_w_toku(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_WYSTAW,
            zlecenie.polecenie,
            *zlecenie.args,
            opis=zlecenie.opis,
            command_id=command_id,
            potwierdzono_9a=potwierdzono_9a,
            potwierdzono_przesuniecie_progu_oss=potwierdzono_przesuniecie_progu_oss,
            **zlecenie.kwargs,
        )

    def _zlecenie_lokalne(
        self, nip: str, pozycje: tuple[PozycjaFaktury, ...], termin_platnosci: date | None
    ) -> _Zlecenie | None:
        try:
            zbuduj_dane = self._przygotuj_dane(nip, pozycje)
            gtu = polecenia.kody_gtu_z_formularza(self._pole_gtu.text())
        except BladFormularzaFakturyError as e:
            QMessageBox.warning(self, "Nieprawidłowe dane faktury", str(e))
            return None
        return _Zlecenie(
            polecenia.wystaw_fakture,
            (zbuduj_dane,),
            f"Wystawienie faktury sprzedaży dla nabywcy o NIP {nip}",
            {
                "tryb": self._tryb_wystawienia(),
                "rok": self._rok,
                "nabywca_nip": nip,
                "srodowisko": self._stan.ksef_srodowisko,
                # Podmiot na księgach rachunkowych dostaje
                # kompozycję z dekretem i ROZRACHUNKIEM, a rozrachunek ma
                # datę wymagalności — to pole formularza (`Termin
                # płatności`), które i tak już jedzie na fakturę
                # (`DaneFaktury.termin_platnosci`). Tor KPiR ten argument
                # ignoruje; bez niego okno spółki dostałoby odmowę
                # `KonfiguracjaError`.
                "termin": termin_platnosci,
                "gtu": gtu,
                "tp": self._checkbox_tp.isChecked(),
                "zbycie_srodka_trwalego": self._checkbox_zbycie.isChecked(),
                "zastepuje_fakture_id": self._zastepuje_fakture_id(),
                "potwierdzono_zmiane_daty": self._checkbox_zmiana_daty.isChecked(),
                "http": self._http,
            },
        )

    def _tryb_wystawienia(self) -> str:
        """`online` albo `offline` (offline24, bez przypadku awaryjnego): wartość wybrana w kreatorze."""
        return str(self._combo_tryb_wystawienia.currentData())

    def _pola_naglowka(self) -> dict[str, object]:
        """Pola nagłówka jako napisy dla `wystaw_fakture_z_formularza`; NIP
        i nazwa sprzedawcy idą z configu serwera, NIP nabywcy i termin osobno."""
        sprzedaz = self._data_sprzedazy_zlecenia()
        return {
            "data_wystawienia": _data_z_pola(self._data_wystawienia).isoformat(),
            "data_sprzedazy": "" if sprzedaz is None else sprzedaz.isoformat(),
            "miejsce_wystawienia": self._pole_miejsce.text(),
            "sprzedawca_adres_l1": self._pole_sprzedawca_adres_l1.text(),
            "sprzedawca_adres_l2": self._pole_sprzedawca_adres_l2.text(),
            "nabywca_nazwa": self._pole_nazwa.text(),
            "nabywca_adres_l1": self._pole_adres_l1.text(),
            "nabywca_adres_l2": self._pole_adres_l2.text(),
            "tryb_vat": self._combo_tryb_vat.currentText(),
            "usluga_budowlana": self._checkbox_usluga_budowlana.isChecked(),
            "usluga_art19a_5pkt4": self._checkbox_art19a_5pkt4.isChecked(),
            "usluga_okresowa": self._checkbox_okresowa.isChecked(),
            "usluga_art19a_ust3_4": self._checkbox_art19a_ust3_4.isChecked(),
            "potwierdzenie_wywozu": self._checkbox_potwierdzenie_wywozu.isChecked(),
            "okres_od": self._pole_okres_od.text().strip(),
            "okres_do": self._pole_okres_do.text().strip(),
            "waluta": self._pole_waluta.text().strip(),
            "nabywca_kod_kraju": self._pole_kraj_nabywcy.text().strip(),
            "nabywca_rodzaj_id": self._combo_rodzaj_id.currentText(),
            "kurs_vat": self._pole_kurs_vat.text(),
            "tabela_vat": self._pole_tabela_vat.text(),
            "data_publikacji_vat": self._pole_data_kursu_vat.text(),
            "kurs_pit": self._pole_kurs_pit.text(),
            "tabela_pit": self._pole_tabela_pit.text(),
            "data_publikacji_pit": self._pole_data_kursu_pit.text(),
            "nabywca_rozlicza_podatek": self._combo_rozlicza_podatek.currentText(),
            "vat_ue_posrednik": self._combo_posrednik.currentText(),
            "vat_ue_ostatni": self._pole_vat_ue_ostatni.text(),
            "jst": self._combo_jst.currentText(),
            "jst_nip": self._pole_jst_nip.text(),
            "jst_nazwa": self._pole_jst_nazwa.text(),
            "gv": self._combo_gv.currentText(),
            "gv_nip": self._pole_gv_nip.text(),
            "gv_nazwa": self._pole_gv_nazwa.text(),
            "zwolnienie_sme_kraj": self._pole_zwolnienie_sme.text().strip(),
            "faktura_do_paragonu": self._checkbox_fp.isChecked(),
        }

    def _pobierz_kurs(self, tryb: str) -> None:
        """Kurs NBP na kliknięcie użytkownika (`tryb` "vat" albo "pit"). Dzień szukania
        wyznacza domena (`dzien_powstania_kursu_vat` / `dzien_powstania_kursu_pit`), nie okno. Wynik to
        propozycja wpisana w pola kursu: wystawienie jest zatwierdzeniem."""
        waluta = self._pole_waluta.text().strip()
        if not waluta or waluta == "PLN":
            QMessageBox.warning(
                self, "Kurs NBP", "Faktura w PLN nie ma kursu NBP. Podaj walutę, np. EUR."
            )
            return
        data_wystawienia = _data_z_pola(self._data_wystawienia)
        data_sprzedazy = _data_z_pola(self._data_sprzedazy)
        try:
            if tryb == "vat":
                dzien = dzien_powstania_kursu_vat(
                    data_sprzedazy,
                    data_wystawienia,
                    usluga_budowlana=self._checkbox_usluga_budowlana.isChecked(),
                    nabywca_rodzaj_id=self._combo_rodzaj_id.currentText(),
                    wdt=any(w.stawka_vat == "0 WDT" for w in self._zbierz_wiersze()),
                    usluga_art19a_5pkt4=self._checkbox_art19a_5pkt4.isChecked(),
                    termin_platnosci=self._termin_wybrany(),
                )
                id_polecenia = _POL_KURS_VAT
            else:
                dzien = dzien_powstania_kursu_pit(
                    data_sprzedazy, data_wystawienia, okresowa=self._checkbox_okresowa.isChecked()
                )
                id_polecenia = _POL_KURS_PIT
        except ValueError as e:
            QMessageBox.warning(self, "Kurs NBP", str(e))
            return
        self._kontekst.wyslij(
            self._watek,
            id_polecenia,
            polecenia.pobierz_kurs_nbp,
            waluta=waluta,
            na_dzien=dzien,
            client=self._http,
            opis=f"Pobranie kursu NBP ({tryb}) dla {waluta} na dzień {dzien.isoformat()}",
        )

    def _wyczysc_kursy(self) -> None:
        # Kurs NBP należy do waluty, z którą został pobrany. Po zmianie waluty stary kurs
        # przeszedłby walidację: domena sprawdza tylko datę tabeli, a walutę bierze z pola.
        for pole in (
            self._pole_kurs_vat,
            self._pole_tabela_vat,
            self._pole_data_kursu_vat,
            self._pole_kurs_pit,
            self._pole_tabela_pit,
            self._pole_data_kursu_pit,
        ):
            pole.clear()

    def _pokaz_kurs(self, id_polecenia: object, wynik) -> None:
        if wynik.blad is not None:
            QMessageBox.warning(self, "Kurs NBP", wynik.komunikat)
            return
        if wynik.waluta.upper() != self._pole_waluta.text().strip().upper():
            # Spóźniona odpowiedź sprzed zmiany waluty: kurs innej waluty nie trafia do pól.
            QMessageBox.warning(
                self,
                "Kurs NBP",
                f"Kurs dotyczy waluty {wynik.waluta}, a faktura jest w innej walucie. "
                "Nic nie zostało wpisane; pobierz kurs ponownie.",
            )
            return
        if id_polecenia == _POL_KURS_VAT:
            pola = (self._pole_kurs_vat, self._pole_tabela_vat, self._pole_data_kursu_vat)
        else:
            pola = (self._pole_kurs_pit, self._pole_tabela_pit, self._pole_data_kursu_pit)
        kurs_pole, tabela_pole, data_pole = pola
        kurs_pole.setText(wynik.kurs_do_wpisania or "")
        tabela_pole.setText(wynik.tabela or "")
        data_pole.setText(wynik.data_publikacji.isoformat() if wynik.data_publikacji else "")
        QMessageBox.information(self, "Kurs NBP", wynik.komunikat)

    def _zlecenie_zdalne(self, nip: str, termin_platnosci: date | None) -> _Zlecenie:
        """Okno zdalne: serwer dostaje napisy formularza i sam buduje dane,
        waliduje i wybiera tor księgowy (walidacja zostaje po stronie usługi).
        Polecenie idzie w `potwierdzone(...)`, bo kliknięcie w dialogu potwierdzenia
        wysyłki (albo modalu 9a) już padło."""
        self._nierozstrzygniete = None
        self._przycisk_sprawdz_stan.setVisible(False)
        self._etykieta_siec.setText("")
        return _Zlecenie(
            potwierdzone_w_dialogu(self._watek, polecenia.wystaw_fakture_z_formularza),
            (),
            f"Wystawienie faktury sprzedaży dla nabywcy o NIP {nip}",
            {
                "rok": self._rok,
                "nabywca_nip": nip,
                "srodowisko": self._stan.ksef_srodowisko,
                "pola": self._pola_naglowka(),
                "pozycje": [dataclasses.asdict(wiersz) for wiersz in self._zbierz_wiersze()],
                "tryb": self._tryb_wystawienia(),
                "termin": termin_platnosci,
                "gtu": self._pole_gtu.text(),
                "tp": self._checkbox_tp.isChecked(),
                "zbycie_srodka_trwalego": self._checkbox_zbycie.isChecked(),
                "zastepuje_fakture_id": self._zastepuje_fakture_id(),
                "potwierdzono_zmiane_daty": self._checkbox_zmiana_daty.isChecked(),
                "http": self._http,
            },
        )

    def _ustaw_nierozstrzygniete(self, wyjatek: WynikNierozstrzygniety) -> None:
        """Zapis wysłany, wyniku brak: serwer mógł wystawić fakturę. Formularz
        zostaje, „Wystaw fakturę” zostaje wyłączone (ponowienie grozi
        duplikatem), a przycisk pyta serwer o stan polecenia. Bez automatycznego
        ponowienia."""
        self._nierozstrzygniete = wyjatek
        self._ustaw_ksef_niedostepny(
            "NIE WIADOMO, czy serwer wystawił tę fakturę: wysłano polecenie, a odpowiedź nie "
            "dotarła. Nie wystawiaj jej drugi raz — to grozi duplikatem w rejestrze KSeF. "
            "Użyj „Sprawdź stan polecenia”: zapyta serwer, czy polecenie zostało wykonane."
        )
        self._przycisk_sprawdz_stan.setVisible(True)
        self._przycisk_sprawdz_stan.setEnabled(True)

    def _sprawdz_stan_polecenia(self) -> None:
        nierozstrzygniete = self._nierozstrzygniete
        if nierozstrzygniete is None or not isinstance(self._watek, WatekZdalny):
            return
        self._przycisk_sprawdz_stan.setEnabled(False)
        self._etykieta_status.setText("Pytanie serwera o stan polecenia…")
        self._watek.sprawdz_stan_polecenia(_POL_STAN_POLECENIA, nierozstrzygniete.command_id)

    def _stan_polecenia_gotowy(self, token: object, odpowiedz: object) -> None:
        if token != _POL_STAN_POLECENIA or self._nierozstrzygniete is None:
            return
        assert isinstance(odpowiedz, dict)
        self._przycisk_sprawdz_stan.setEnabled(True)
        self._etykieta_status.setText("")
        stan = odpowiedz.get("stan")
        if stan == "brak":
            # Serwer nie ma śladu polecenia: nic nie powstało, ponowienie jest bezpieczne. Idzie z tym samym
            # `command_id`, więc gdyby pierwsza próba jednak ruszyła po odpowiedzi, serwer odmowi drugiego wykonania.
            self._ponow_command_id = self._nierozstrzygniete.command_id
            self._zdejmij_nierozstrzygniete()
            self._etykieta_siec.setText(
                "Serwer nie ma śladu tego polecenia — faktura NIE została wystawiona. "
                "Możesz ją wystawić ponownie; serwer nie wykona jej dwa razy."
            )
            self._ustaw_zajety(False)
        elif stan == "w_toku":
            self._etykieta_siec.setText(
                "Serwer nadal wykonuje to polecenie. Poczekaj chwilę i sprawdź jeszcze raz; "
                "nie wystawiaj faktury ponownie."
            )
        elif stan == "przerwane":
            # Proces serwera padł po rezerwacji i nie zapisał zakończenia, więc nie ma czego dokończyć. Nie wiadomo,
            # czy wysyłka doszła do KSeF, dlatego „Wystaw fakturę” zostaje wyłączone (przez `_siec_niedostepna`), a okno
            # tylko pokazuje kopię do sprawdzenia. Zamknięcie zostaje możliwe, z pytaniem w `reject`.
            self._przycisk_sprawdz_stan.setVisible(False)
            if isinstance(self._watek, WatekZdalny):
                self._watek.odswiez_kopie()
            self._etykieta_siec.setText(
                "Serwer przerwał polecenie. Sprawdź listę faktur i próby KSeF w odświeżonej kopii przed ponownym wystawieniem"
            )
        else:
            self._przycisk_sprawdz_stan.setVisible(False)
            if isinstance(self._watek, WatekZdalny):
                self._watek.odswiez_kopie()
            wpisy = [w for w in odpowiedz.get("wpisy") or [] if isinstance(w, dict)]
            wystawienie = next((w for w in wpisy if w.get("operacja") in _OPERACJE_WYSTAWIENIA), None)
            odrzucenie = next((w for w in wpisy if w.get("operacja") == _OPERACJA_ODRZUCENIA), None)
            niedokonczony = any(w.get("operacja") in _OPERACJE_NIEDOKONCZONEGO_ZAPISU for w in wpisy)
            odmowa_kpir = any(w.get("operacja") == _OPERACJA_ODMOWY_KPIR for w in wpisy)
            if wystawienie is not None and (niedokonczony or odmowa_kpir):
                zdania = []
                if odmowa_kpir:
                    zdania.append(_ZDANIE_ODMOWA_KPIR)
                if niedokonczony:
                    zdania.append(_ZDANIE_NIEDOKONCZONY_ZAPIS)
                self._pokaz_niedokonczony_zapis("\n\n".join(zdania))
            elif wystawienie is not None:
                # Numer faktury leży w danych wpisu dziennika, a `stan` podaje tylko jego
                # identyfikator. Odczyt idzie z kopii, którą kolejka odświeża tuż przed nim.
                self._etykieta_siec.setText("Serwer wykonał to polecenie — odczytuję numer wystawionej faktury…")
                self._kontekst.wyslij(
                    self._watek,
                    _POL_WPIS_WYSTAWIENIA,
                    polecenia.pobierz_wpis_historii,
                    int(wystawienie["id"]),
                    opis="Odczyt wpisu dziennika o wystawieniu faktury",
                )
            elif odrzucenie is not None:
                # KSeF odrzucił fakturę, polecenie jest wykonane: poprawiona faktura to nowe zlecenie, więc nowy id.
                self._ponow_command_id = None
                # Numer i powód odmowy leżą w danych wpisu, jak numer przy wystawieniu wyżej.
                self._etykieta_siec.setText(
                    "Serwer wykonał to polecenie, ale KSeF ODRZUCIŁ fakturę. Odczytuję powód odmowy…"
                )
                self._kontekst.wyslij(
                    self._watek,
                    _POL_WPIS_ODRZUCENIA,
                    polecenia.pobierz_wpis_historii,
                    int(odrzucenie["id"]),
                    opis="Odczyt wpisu dziennika o odrzuceniu faktury przez KSeF",
                )
            else:
                # Serwer zakończył polecenie bez wpisu o wystawieniu: faktury nie ma w dzienniku
                # albo wynik jest nieznany. Nie mówimy „wystawiona”, a formularz zostaje zablokowany.
                self._etykieta_siec.setText(_ZDANIE_BEZ_WPISU_O_WYSTAWIENIU)

    def _pokaz_niedokonczony_zapis(self, zdanie: str) -> None:
        """Faktura jest w KSeF (serwer ma wpis o wystawieniu), a zapis po wysyłce nie został
        dokończony. Numer i ostrzeżenia z wyniku nie wracają tą drogą, więc okno mówi to, co
        po `nie_dokonczono` z wyniku: nie wysyłać drugi raz i dokończyć księgowanie."""
        self._nierozstrzygniete = None
        QMessageBox.warning(self, "Faktura w KSeF: zapis niedokończony", zdanie)
        self.faktura_wystawiona.emit()
        self.accept()

    def _zdejmij_stan_nierozstrzygniety_po_potwierdzeniu(self) -> None:
        """Serwer potwierdził wystawienie, więc los faktury jest znany: zamknięcie kreatora nie pyta o niego.
        Przycisk pytania o stan znika, ale „Wystaw fakturę” zostaje zablokowane, bo faktura jest już w KSeF;
        dlatego nie wołamy `_zdejmij_nierozstrzygniete`, które przywraca wysyłkę."""
        self._nierozstrzygniete = None
        self._przycisk_sprawdz_stan.setVisible(False)

    def _zdejmij_nierozstrzygniete(self) -> None:
        """Stan polecenia rozstrzygnięty tak, że ponowne wystawienie jest bezpieczne:
        kreator wraca do stanu sprzed wysyłki, bez blokady „Wystaw fakturę”."""
        self._nierozstrzygniete = None
        self._siec_niedostepna = False
        self._przycisk_wystaw.setToolTip("")
        self._przycisk_sprawdz_stan.setVisible(False)

    @staticmethod
    def _dane_wpisu(wpis: object) -> dict[str, object]:
        try:
            surowe = json.loads(getattr(wpis, "dane_po", "") or "{}")
        except json.JSONDecodeError:
            return {}
        return surowe if isinstance(surowe, dict) else {}

    def _pokaz_wystawienie_z_dziennika(self, wpis: object) -> None:
        """Wynik odczytu wpisu dziennika po `zakonczone`: numer faktury z danych wpisu
        i zamknięcie kreatora tak jak po udanym wystawieniu."""
        dane = self._dane_wpisu(wpis)
        numer = dane.get("numer")
        if not numer:
            self._zdejmij_stan_nierozstrzygniety_po_potwierdzeniu()
            self._etykieta_siec.setText(_ZDANIE_WYSTAWIONA_BEZ_NUMERU)
            self.faktura_wystawiona.emit()
            return
        self._nierozstrzygniete = None
        QMessageBox.information(
            self,
            "Faktura wystawiona",
            tresc_wystawienia(str(numer), str(dane.get("status") or "offline"), dane.get("nr_ksef")),
        )
        self.faktura_wystawiona.emit()
        self.accept()

    def _pokaz_odrzucenie_z_dziennika(self, wpis: object) -> None:
        """KSeF odrzucił fakturę z polecenia, którego odpowiedź zginęła. Kreator robi
        dokładnie to, co po `FakturaOdrzuconaError` z wystawienia: ta sama ścieżka
        `_blad` z tym samym wyjątkiem (numer i powód z wpisu dziennika serwera),
        czyli okno odmowy, formularz zostaje, „Wystaw fakturę” odblokowane."""
        dane = self._dane_wpisu(wpis)
        numer, faktura_id, powod = dane.get("numer"), dane.get("faktura_id"), dane.get("powod")
        if not isinstance(numer, str) or not isinstance(faktura_id, int):
            self._blad_odczytu_odrzucenia(_POL_WPIS_ODRZUCENIA, ValueError("wpis bez numeru faktury"))
            return
        self._zdejmij_nierozstrzygniete()
        self._etykieta_siec.setText("")
        odmowa = FakturaOdrzuconaError.z_odmowy(
            faktura_id=faktura_id, numer=numer, powod=powod if isinstance(powod, str) else None
        )
        self._blad(_POL_WYSTAW, odmowa)

    def _blad_odczytu_odrzucenia(self, id_polecenia: object, wyjatek: BaseException) -> None:
        """Odmowa KSeF jest pewna (wpis `faktura_odrzucona_ksef` tego polecenia), nie
        udało się tylko odczytać jej numeru i powodu: „Wystaw fakturę” odblokowane jak
        po odmowie, powód w historii zdarzeń."""
        self._zdejmij_nierozstrzygniete()
        self._ustaw_zajety(False)
        self._etykieta_siec.setText(
            "Serwer wykonał to polecenie, ale KSeF ODRZUCIŁ fakturę — faktura NIE została "
            "wystawiona. Powód jest w historii zdarzeń (kopia serwera odświeża się teraz)."
        )

    def _blad_odczytu_wystawienia(self, id_polecenia: object, wyjatek: BaseException) -> None:
        """Faktura powstała (serwer ma wpis o wystawieniu), nie udało się tylko odczytać jej numeru."""
        self._zdejmij_stan_nierozstrzygniety_po_potwierdzeniu()
        self._etykieta_siec.setText(_ZDANIE_WYSTAWIONA_BEZ_NUMERU)
        self.faktura_wystawiona.emit()

    def _stan_polecenia_blad(self, token: object, wyjatek: object) -> None:
        if token != _POL_STAN_POLECENIA or self._nierozstrzygniete is None:
            return
        assert isinstance(wyjatek, BaseException)
        self._przycisk_sprawdz_stan.setEnabled(True)
        self._etykieta_status.setText("")
        pokaz_blad_domenowy(self, wyjatek)

    def _ustaw_wysylke_w_toku(self, w_toku: bool) -> None:
        # Od zlecenia wysyłki do odpowiedzi serwera nie ma czego cofać: „Anuluj” i zamknięcie
        # okna nic by nie przerwały, a okno z numerem i ostrzeżeniami zniknęłoby razem z nimi.
        self._wysylka_w_toku = w_toku
        self._przycisk_anuluj.setEnabled(not w_toku)

    def reject(self) -> None:
        # Esc, przycisk „Anuluj” i zamknięcie okna (Qt przez `closeEvent`) wołają tę metodę.
        if self._wysylka_w_toku:
            QMessageBox.warning(
                self,
                "Wysyłka w toku",
                "Wysyłki faktury do KSeF nie da się przerwać. Poczekaj na odpowiedź serwera; "
                "numer i ostrzeżenia pokażą się po niej.",
            )
            return
        # Odczyt rachunku jeszcze trwa: pytanie o wysyłkę ma się pokazać w tym oknie, więc zamknięcie czeka.
        if self._po_odczycie_rachunku is not None:
            QMessageBox.warning(
                self,
                "Sprawdzanie rachunku",
                "Trwa sprawdzenie rachunku przed wysyłką. Poczekaj chwilę, a potem zdecyduj, czy wysłać fakturę.",
            )
            return
        # Wynik nierozstrzygnięty: bez zamknięcia kreatora nie da się zapytać o stan polecenia, więc zamknięcie
        # wymaga potwierdzenia, a domyślna odpowiedź to Nie.
        if self._nierozstrzygniete is not None:
            odpowiedz = QMessageBox.question(
                self,
                "Nieznany los faktury",
                "Po zamknięciu nie da się sprawdzić stanu tego polecenia. Zanim wystawisz ponownie, zajrzyj na "
                "listę faktur. Zamknąć?",
                buttons=QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                defaultButton=QMessageBox.StandardButton.No,
            )
            if odpowiedz != QMessageBox.StandardButton.Yes:
                return
        super().reject()

    def _ustaw_zajety(self, zajety: bool, komunikat: str = "") -> None:
        # `_siec_niedostepna` (stan 6 ścieżki wysyłki) trzyma „Wystaw
        # fakturę" wyłączony NIEZALEŻNIE od tego, czy akurat trwa jakieś
        # zlecenie — inaczej `_ustaw_zajety(False)` z gałęzi błędu sam
        # odblokowałby przycisk tuż po tym, jak stan 6 go wyłączył.
        # „Sprawdź NIP" celowo NIE jest tym objęty: biała lista to inna
        # usługa i jej dostępność nie zależy od dostępności KSeF.
        self._przycisk_wystaw.setEnabled(not zajety and not self._siec_niedostepna)
        self._przycisk_sprawdz_nip.setEnabled(not zajety)
        self._etykieta_status.setText(komunikat)
        self._ustaw_formularz_aktywny(not zajety)

    def _ustaw_formularz_aktywny(self, aktywny: bool) -> None:
        """Pola formularza, kursy i odpięcie są nieaktywne, gdy pytanie o wysyłkę czeka na odczyt rachunku.
        Pytanie pokazuje sumy z chwili kliknięcia, a zapis czyta formularz od nowa, więc zmiana pola w tym czasie
        dałaby fakturę inną niż potwierdzona."""
        self._wnetrze.setEnabled(aktywny)
        self._przycisk_kurs_vat.setEnabled(aktywny)
        self._przycisk_kurs_pit.setEnabled(aktywny)
        self._przycisk_odepnij.setEnabled(aktywny)

    def _ustaw_ksef_niedostepny(self, powod: str) -> None:
        self._siec_niedostepna = True
        self._etykieta_siec.setText(powod)
        self._przycisk_wystaw.setToolTip(powod)
        self._ustaw_zajety(False)

    # --- routing wyników wątku roboczego ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        # Zapadka na zaległe odpowiedzi — pierwsza instrukcja metody,
        # przed jakimkolwiek wpisem do interfejsu (patrz `kontekst_powloki.py`).
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_SZKIC:
            self._pokaz_wznowienie(wynik)
        elif id_polecenia in (_POL_KURS_VAT, _POL_KURS_PIT):
            self._pokaz_kurs(id_polecenia, wynik)
        elif id_polecenia == _POL_OSTRZEZENIE_RACHUNKU:
            self._pokaz_ostrzezenie_rachunku(wynik)
        elif id_polecenia == _POL_ODEPNIJ:
            self._pokaz_odpiecie(wynik)
        elif id_polecenia == _POL_ODRZUCONE:
            self._pokaz_odrzucone(wynik)
        elif id_polecenia == _POL_SPRAWDZ_NIP:
            self._ustaw_zajety(False)
            self._pokaz_wynik_weryfikacji(wynik)
        elif id_polecenia == _POL_WYSTAW:
            self._ustaw_wysylke_w_toku(False)
            self._ustaw_zajety(False)
            self._pokaz_sukces(wynik)
        elif id_polecenia == _POL_WPIS_WYSTAWIENIA:
            self._pokaz_wystawienie_z_dziennika(wynik)
        elif id_polecenia == _POL_WPIS_ODRZUCENIA:
            self._pokaz_odrzucenie_z_dziennika(wynik)

    def _pokaz_wynik_weryfikacji(self, wynik) -> None:
        # Odpowiedź na sprawdzenie innego NIP-u (pole zmieniono, zanim wykaz odpowiedział): nie wolno jej wpisać
        # ani do etykiety, ani do pól.
        if self._pole_nip.text().strip() != self._nip_sprawdzany:
            return
        # Stan 6 ścieżki pomocniczej. MUSI stać przed gałęzią
        # `znaleziony`, bo przy awarii zapytania `znaleziony` jest
        # `False` — a to jest wtedy brak odpowiedzi, nie odpowiedź
        # odmowna. Bez tej gałęzi zerwane łącze wypisywało „Kontrahent
        # NIEZNALEZIONY na białej liście VAT", czyli twierdzenie O
        # KONTRAHENCIE, którego nikt nie sprawdził — i to twierdzenie
        # fałszywe, prowadzące właściciela do wniosku, że ma do czynienia
        # z podmiotem spoza wykazu.
        #
        # Ta sama trójstanowość, którą `kontrahenci.bialalista.WynikRachunku`
        # nazywa u siebie wprost („awarii sieci nie da się pomylić z
        # odpowiedzią odmowną"): tak / nie / nie wiadomo.
        if wynik.blad:
            self._etykieta_weryfikacji.setText(
                "Nie udało się sprawdzić kontrahenta w wykazie podatników VAT — "
                "pozostaje NIESPRAWDZONY. To NIE znaczy „nieznaleziony”: wykaz nie "
                "odpowiedział, więc o tym kontrahencie nadal nic nie wiadomo. "
                "Fakturę można wystawić mimo to; ponów sprawdzenie przyciskiem "
                f"„Sprawdź NIP”, gdy połączenie wróci.\n\nSzczegóły: {wynik.blad}"
            )
            self._dopisz_ostrzezenie_nabywcy_szkicu()
            return
        if wynik.znaleziony:
            self._etykieta_weryfikacji.setText(
                f"Znaleziono: {wynik.nazwa} — status VAT: {wynik.status_vat} "
                f"(sprawdzono {wynik.data_sprawdzenia.isoformat()})"
            )
            if wynik.nazwa and not self._pole_nazwa.text().strip():
                self._pole_nazwa.setText(wynik.nazwa)
                self._nazwa_z_wykazu = wynik.nazwa
            if wynik.adres and not self._pole_adres_l1.text().strip():
                self._pole_adres_l1.setText(wynik.adres)
                self._adres_z_wykazu = wynik.adres
        else:
            self._etykieta_weryfikacji.setText("Kontrahent NIEZNALEZIONY na białej liście VAT.")

        for ostrzezenie in wynik.ostrzezenia:
            self._etykieta_weryfikacji.setText(
                self._etykieta_weryfikacji.text() + f"\nOSTRZEŻENIE: {ostrzezenie}"
            )
        self._dopisz_ostrzezenie_nabywcy_szkicu()

    def _pokaz_sukces(self, wynik) -> None:
        wystawienie = wynik.wystawienie
        tresc = tresc_wystawienia(wystawienie.numer, wystawienie.status, wystawienie.nr_ksef)
        QMessageBox.information(self, "Faktura wystawiona", tresc)
        #: `ostrzezenia_bialej_listy` jedzie w `WynikWystawienia` od
        # (usunięty stamtąd `print` — domenowa warstwa nie ma
        # odbiorcy na stdout, patrz `faktury/wystaw.py`), a CLI je już
        # wypisuje (`__main__.py::_polecenie_faktury_wystaw`). To okno do
        # dziś było jedynym odbiorcą, który je gubił — faktura już
        # POWSTAŁA (ta metoda jest wołana PO udanym wystawieniu), więc to
        # OSTRZEŻENIE, nigdy blokada: właściciel ma prawo wystawić
        # fakturę mimo wpisu spoza białej listy, dokładnie jak przy
        # urzędzie skarbowym w.
        if wystawienie.ostrzezenia_bialej_listy:
            QMessageBox.warning(
                self,
                "Faktura wystawiona — sprawdź białą listę VAT",
                "\n\n".join(wystawienie.ostrzezenia_bialej_listy),
            )
        # 0 WDT i np II: przypomnienie o informacji podsumowującej VAT UE (art. 100 ust. 3).
        # Faktura już powstała, więc to ostrzeżenie, nie blokada.
        if wystawienie.ostrzezenia_vat_ue:
            QMessageBox.warning(
                self,
                "Faktura wystawiona — VAT UE",
                "\n\n".join(wystawienie.ostrzezenia_vat_ue),
            )
        #: bliźniak /, ten sam mechanizm dla innego ostrzeżenia —
        # `ostrzezenia_bezpieczenstwa` jedzie w `WynikWystawienia` od 
        # (usunięty stamtąd `print` w `core/sekrety.py` — plaintext hasło do
        # .p12 nie ma odbiorcy na stdout), a CLI je już wypisuje
        # (`__main__.py::_polecenie_faktury_wystaw`). Faktura już POWSTAŁA,
        # więc to OSTRZEŻENIE, nigdy blokada — właściciel ma prawo trzymać
        # jawne hasło, jeśli świadomie tak wybrał.
        if wystawienie.ostrzezenia_bezpieczenstwa:
            QMessageBox.warning(
                self,
                "Faktura wystawiona — ostrzeżenie o sekretach",
                "\n\n".join(wystawienie.ostrzezenia_bezpieczenstwa),
            )
        if wystawienie.ostrzezenia_limitu_vat:
            QMessageBox.warning(
                self,
                "Faktura wystawiona — limit zwolnienia z VAT",
                "\n\n".join(wystawienie.ostrzezenia_limitu_vat),
            )
        if wystawienie.ostrzezenia_terminu:
            QMessageBox.warning(
                self,
                "Faktura wystawiona: termin wystawienia",
                "\n\n".join(wystawienie.ostrzezenia_terminu),
            )
        # Faktura jest już w KSeF: zastrzeżenie zamyka kreator i nie wraca do „Wystaw fakturę” (C097#1).
        zastrzezenie = zastrzezenie_po_wysylce(wynik)
        if zastrzezenie is not None:
            QMessageBox.warning(self, "Faktura w KSeF: zapis niedokończony", zastrzezenie)
        if isinstance(wynik, WynikWystawieniaIZaksiegowania) and wynik.ostrzezenie_zapisu:
            QMessageBox.warning(
                self,
                "Faktura wystawiona: termin zapisu w KPiR",
                wynik.ostrzezenie_zapisu,
            )
        # Plik UPO nie zależy od torów: KPiR i księgi (`WynikWystawieniaIZadekretowania`) niosą to samo pole.
        if wynik.wystawienie.ostrzezenie_pliku_upo is not None:
            QMessageBox.warning(
                self,
                "Faktura wystawiona: plik UPO nie zapisany",
                wynik.wystawienie.ostrzezenie_pliku_upo,
            )
        self.faktura_wystawiona.emit()
        self.accept()

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if id_polecenia != _POL_WYSTAW:
            self._ustaw_zajety(False)
            # Stan 6 ścieżki POMOCNICZEJ (biała lista) NIE przychodzi tędy:
            # `kontrahenci.bialalista.sprawdz` łapie `httpx.HTTPError` u
            # siebie i zwraca `WynikWeryfikacji` z ustawionym polem `blad`,
            # zamiast rzucać. Obsługa siedzi w `_pokaz_wynik_weryfikacji`.
            pokaz_blad_domenowy(self, wyjatek)
            return

        self._ustaw_wysylke_w_toku(False)
        self._ustaw_zajety(False)
        # Stan 6 ścieżki WYSYŁKI — musi stać PRZED gałęziami domenowymi,
        # bo `httpx.TransportError` nie jest błędem domenowym i nie niesie
        # odpowiedzi KSeF. Świadomie ŻADNEGO `pokaz_blad_domenowy`:
        # w stanie 6 dane lokalne zostają widoczne, a modalne
        # okno przesłoniłoby formularz, którego treść jest w tym momencie
        # jedynym zapisem tego, co właściciel wpisał. Treść zdania — patrz
        # docstring modułu: mówi, czego NIE WIADOMO, i odsyła do jedynej
        # ścieżki, która to rozstrzyga.
        #
        # Zmierzone, że tu NIE MA drugiego źródła tego wyjątku, które
        # kazałoby napisać łagodniejsze zdanie: krok białej listy
        # (`kontrahenci.bialalista.sprawdz`, wcześniejszy w orkiestracji)
        # łapie `httpx.HTTPError` u siebie i zwraca wynik z polem `blad`
        # zamiast rzucać. Każdy `TransportError`, który dolatuje tutaj,
        # pochodzi więc z odcinka PO `otworz_probe` (uwierzytelnienie albo
        # sama wysyłka) — czyli próba jest już otwarta i zdanie niżej
        # opisuje prawdę, a nie najgorszy przypadek na wszelki wypadek.
        if isinstance(wyjatek, WynikNierozstrzygniety):
            self._ustaw_nierozstrzygniete(wyjatek)
            return

        if (
            isinstance(wyjatek, OdmowaSerweraError)
            and wyjatek.kod == KOD_COMMAND_ID_ZREALIZOWANY
            and self._ponow_command_id is not None
            and isinstance(self._watek, WatekZdalny)
        ):
            # Wpis tego id jest już w dzienniku serwera (późna pierwsza próba). Kolejne wysłanie dostałoby to samo
            # „już wykonane”, a faktura może być w KSeF, więc rozstrzyga pytanie o stan z tym id.
            self._ustaw_nierozstrzygniete(
                WynikNierozstrzygniety(
                    str(wyjatek),
                    command_id=self._ponow_command_id,
                    podmiot=self._watek.podmiot,
                    nazwa="wystaw_fakture_z_formularza",
                )
            )
            return

        if isinstance(wyjatek, httpx.TransportError):
            # Wynik nieznany: id zostaje, bo wpis mógł już powstać po stronie serwera, a nowy UUID zdublowałby fakturę.
            self._ustaw_ksef_niedostepny(
                "Połączenie z KSeF zerwane w trakcie wysyłki — NIE WIADOMO, czy "
                "faktura została przyjęta. Zerwane połączenie wygląda po tej "
                "stronie tak samo niezależnie od tego, co zdążył zrobić serwer, "
                "więc próba wysyłki pozostaje OTWARTA. Nie wystawiaj tej faktury "
                "drugi raz — to grozi duplikatem w rejestrze KSeF. Zamknij kreator "
                "i użyj „Przerwane wysyłki” na ekranie Faktury sprzedaży: tamten "
                "przycisk zapyta KSeF o stan tej próby i rozstrzygnie go."
            )
            return

        # Odmowa serwera i wyjątek adaptera zostawiają id w dzienniku, jeśli doszły do rezerwacji, a nie odróżniamy
        # tego po stronie okna. Ponowienie z tym id dostałoby „już wykonane”, więc zerujemy przy każdej odmowie, także
        # przy odmowie 9a, której właściciel nie potwierdzi. Brak odpowiedzi i kopia nieaktualna nic nie zapisują: id zostaje.
        nic_nie_zapisano = isinstance(wyjatek, OknoError) or (
            isinstance(wyjatek, OdmowaSerweraError) and wyjatek.kod == KOD_KOPIA_NIEAKTUALNA
        )
        if not nic_nie_zapisano:
            self._ponow_command_id = None

        if isinstance(wyjatek, PodatkiError) and wyjatek.kod == "podatki.ryzyko_utraty_liniowego":
            modal = Modal9aDialog(str(wyjatek), parent=self)
            if modal.exec() == QDialog.DialogCode.Accepted:
                self._wyslij_ostatnia(potwierdzono_9a=True)
            return

        if isinstance(wyjatek, OssError) and wyjatek.kod == "oss.prog_przesuniety":
            # Odmowa przed numerem: zlecenie wraca do formularza, a potwierdzenie idzie tymi samymi danymi.
            modal_progu = ModalProguOssDialog(str(wyjatek), parent=self)
            if modal_progu.exec() == QDialog.DialogCode.Accepted:
                self._wyslij_ostatnia(potwierdzono_9a=False, potwierdzono_przesuniecie_progu_oss=True)
            return

        if isinstance(wyjatek, (FakturyError, NieprawidloweDaneError)):
            pokaz_blad_domenowy(self, wyjatek)
            return

        pokaz_blad_domenowy(self, wyjatek)

    def _wyrejestruj_bledy(self) -> None:
        router = self._watek.router_bledow
        router.wyrejestruj(_POL_SZKIC)
        router.wyrejestruj(_POL_SPRAWDZ_NIP)
        router.wyrejestruj(_POL_WYSTAW)
        router.wyrejestruj(_POL_ODEPNIJ)
        router.wyrejestruj(_POL_WPIS_WYSTAWIENIA)
        router.wyrejestruj(_POL_WPIS_ODRZUCENIA)
        router.wyrejestruj(_POL_ODRZUCONE)
        router.wyrejestruj(_POL_OSTRZEZENIE_RACHUNKU)

