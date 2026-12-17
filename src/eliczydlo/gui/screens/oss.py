"""Ekran „OSS”: procedura OSS przy sprzedaży na odległość do konsumentów w innych państwach UE
(art. 130a-130d ustawy o VAT): próg i rejestracja, kurs EBC, deklaracja VIU-DO za kwartał z
kwotami do przepisania i odnotowanie złożenia.

Ekran niczego nie liczy: stan, rejestracja, kurs, wydruk i złożenie idą przez `polecenia.*_oss`
(te same funkcje co `oss` w CLI i strona „/oss”). Każde wywołanie biegnie w wątku bazy
(`WatekBazy`), a wynik wraca sygnałem. Program niczego nie wysyła do urzędu.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.powloka import Karta, NakladkaZajetosci, naglowek_ekranu
from eliczydlo.gui.watek_bazy import WatekBazy

_POL_STAN = "oss_stan"
_POL_REJESTRACJA = "oss_rejestracja"
_POL_KURS = "oss_kurs_ebc"
_POL_DEKLARACJA = "oss_deklaracja"
_POL_ZLOZENIE = "oss_zlozenie"


def _kontener(uklad: QHBoxLayout) -> QWidget:
    """Pasek poziomy jako widget, bo karta przyjmuje widgety, nie układy."""
    kontener = QWidget()
    kontener.setLayout(uklad)
    return kontener


def _kwartaly() -> QComboBox:
    wybor = QComboBox()
    wybor.addItems(["1", "2", "3", "4"])
    return wybor


class EkranOss(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, self._podmiot_zmieniony)

        self._naglowek = naglowek_ekranu("OSS")

        # --- próg i rejestracja ---
        self._dzien_stanu = QLineEdit()
        self._dzien_stanu.setPlaceholderText("RRRR-MM-DD")
        self._przycisk_stan = QPushButton("Pokaż stan")
        self._przycisk_stan.clicked.connect(self.pokaz_stan)
        pasek_stan = QHBoxLayout()
        pasek_stan.addWidget(QLabel("Stan na dzień"))
        pasek_stan.addWidget(self._dzien_stanu)
        pasek_stan.addWidget(self._przycisk_stan)
        pasek_stan.addStretch()
        self._karta_stan = Karta("Próg 10 000 euro i rejestracja")
        self._karta_stan.dodaj(QLabel(
            "Próg liczy się osobno za rok bieżący i poprzedni (art. 22a ust. 1 pkt 3 ustawy o VAT). "
            "Po przekroczeniu albo po zgłoszeniu sprzedaż WSTO/TBE idzie w kraju konsumenta."
        ))
        self._karta_stan.dodaj(_kontener(pasek_stan))

        self._dzien_rejestracji = QLineEdit()
        self._dzien_rejestracji.setPlaceholderText("RRRR-MM-DD")
        self._przycisk_rejestracja = QPushButton("Zarejestruj w OSS")
        self._przycisk_rejestracja.clicked.connect(self.zarejestruj)
        pasek_rejestracja = QHBoxLayout()
        pasek_rejestracja.addWidget(QLabel("Od dnia"))
        pasek_rejestracja.addWidget(self._dzien_rejestracji)
        pasek_rejestracja.addWidget(self._przycisk_rejestracja)
        pasek_rejestracja.addStretch()
        self._karta_rejestracja = Karta("Zgłoszenie do procedury")
        self._karta_rejestracja.dodaj(QLabel(
            "Jedna rejestracja na podmiot. Program niczego nie wysyła: zgłoszenie składa się w e-Urzędzie Skarbowym."
        ))
        self._karta_rejestracja.dodaj(_kontener(pasek_rejestracja))

        # --- kurs EBC ---
        self._dzien_kursu = QLineEdit()
        self._dzien_kursu.setPlaceholderText("RRRR-MM-DD (ostatni dzień kwartału)")
        self._kurs = QLineEdit()
        self._kurs.setPlaceholderText("zł za euro, np. 4,25")
        self._zrodlo_kursu = QLineEdit()
        self._zrodlo_kursu.setPlaceholderText("adres publikacji EBC")
        self._przycisk_kurs = QPushButton("Zapisz kurs EBC")
        self._przycisk_kurs.clicked.connect(self.zapisz_kurs)
        pasek_kurs = QHBoxLayout()
        for etykieta, pole in (("Dzień", self._dzien_kursu), ("Kurs", self._kurs), ("Źródło", self._zrodlo_kursu)):
            pasek_kurs.addWidget(QLabel(etykieta))
            pasek_kurs.addWidget(pole)
        pasek_kurs.addWidget(self._przycisk_kurs)
        self._karta_kurs = Karta("Kurs EBC do przeliczenia kwot VIU-DO")
        self._karta_kurs.dodaj(_kontener(pasek_kurs))

        # --- deklaracja VIU-DO ---
        self._rok_deklaracji = QLineEdit()
        self._rok_deklaracji.setPlaceholderText("RRRR")
        self._kwartal_deklaracji = _kwartaly()
        self._przycisk_deklaracja = QPushButton("Pokaż deklarację")
        self._przycisk_deklaracja.clicked.connect(self.pokaz_deklaracje)
        pasek_deklaracja = QHBoxLayout()
        pasek_deklaracja.addWidget(QLabel("Rok"))
        pasek_deklaracja.addWidget(self._rok_deklaracji)
        pasek_deklaracja.addWidget(QLabel("Kwartał"))
        pasek_deklaracja.addWidget(self._kwartal_deklaracji)
        pasek_deklaracja.addWidget(self._przycisk_deklaracja)
        pasek_deklaracja.addStretch()
        self._karta_deklaracja = Karta("Deklaracja VIU-DO za kwartał")
        self._karta_deklaracja.dodaj(QLabel(
            "Kwoty w euro do przepisania do e-formularza VIU-DO. Program niczego nie wysyła."
        ))
        self._karta_deklaracja.dodaj(_kontener(pasek_deklaracja))

        # --- złożenie VIU-DO ---
        self._rok_zlozenia = QLineEdit()
        self._rok_zlozenia.setPlaceholderText("RRRR")
        self._kwartal_zlozenia = _kwartaly()
        self._dzien_zlozenia = QLineEdit()
        self._dzien_zlozenia.setPlaceholderText("RRRR-MM-DD")
        self._identyfikator = QLineEdit()
        self._identyfikator.setPlaceholderText("identyfikator z UPO (nieobowiązkowy)")
        self._przycisk_zlozenie = QPushButton("Odnotuj złożenie")
        self._przycisk_zlozenie.clicked.connect(self.odnotuj_zlozenie)
        pasek_zlozenie = QHBoxLayout()
        pasek_zlozenie.addWidget(QLabel("Rok"))
        pasek_zlozenie.addWidget(self._rok_zlozenia)
        pasek_zlozenie.addWidget(QLabel("Kwartał"))
        pasek_zlozenie.addWidget(self._kwartal_zlozenia)
        pasek_zlozenie.addWidget(QLabel("Złożono"))
        pasek_zlozenie.addWidget(self._dzien_zlozenia)
        pasek_zlozenie.addWidget(self._identyfikator)
        pasek_zlozenie.addWidget(self._przycisk_zlozenie)
        self._karta_zlozenie = Karta("Odnotowanie złożenia VIU-DO")
        self._karta_zlozenie.dodaj(_kontener(pasek_zlozenie))

        # --- wynik ---
        self._wynik = QPlainTextEdit()
        self._wynik.setReadOnly(True)
        self._karta_wynik = Karta("Wynik")
        self._karta_wynik.dodaj(self._wynik, 1)

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._naglowek)
        uklad.addWidget(self._karta_stan)
        uklad.addWidget(self._karta_rejestracja)
        uklad.addWidget(self._karta_kurs)
        uklad.addWidget(self._karta_deklaracja)
        uklad.addWidget(self._karta_zlozenie)
        uklad.addWidget(self._karta_wynik, 1)

        self._zajetosc = NakladkaZajetosci(self)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for pol in (_POL_STAN, _POL_REJESTRACJA, _POL_KURS, _POL_DEKLARACJA, _POL_ZLOZENIE):
            router.zarejestruj(pol, self._blad)

    # --- zlecenia ---

    def pokaz_stan(self) -> None:
        tekst = self._dzien_stanu.text().strip()
        if not tekst:
            self._wynik.setPlainText("Podaj dzień (RRRR-MM-DD), na który pokazać próg.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek, _POL_STAN, polecenia.stan_oss, na_dzien=tekst, opis="Stan progu OSS"
        )

    def zarejestruj(self) -> None:
        tekst = self._dzien_rejestracji.text().strip()
        if not tekst:
            self._wynik.setPlainText("Podaj dzień rejestracji w OSS (RRRR-MM-DD).")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_REJESTRACJA,
            polecenia.zarejestruj_oss,
            data_rejestracji=tekst,
            opis="Rejestracja w OSS",
        )

    def zapisz_kurs(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_KURS,
            polecenia.ustaw_kurs_ebc_oss,
            dzien=self._dzien_kursu.text().strip(),
            kurs=self._kurs.text().strip(),
            zrodlo=self._zrodlo_kursu.text().strip(),
            opis="Kurs EBC do OSS",
        )

    def pokaz_deklaracje(self) -> None:
        rok = self._rok_deklaracji.text().strip()
        if not rok.isdigit():
            self._wynik.setPlainText("Podaj rok deklaracji VIU-DO (liczbę, np. 2027).")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DEKLARACJA,
            polecenia.wydruk_viu_do,
            rok=int(rok),
            kwartal=int(self._kwartal_deklaracji.currentText()),
            opis="Deklaracja VIU-DO",
        )

    def odnotuj_zlozenie(self) -> None:
        rok = self._rok_zlozenia.text().strip()
        if not rok.isdigit():
            self._wynik.setPlainText("Podaj rok deklaracji VIU-DO, którą odnotować (liczbę, np. 2027).")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZLOZENIE,
            polecenia.zloz_viu_do,
            rok=int(rok),
            kwartal=int(self._kwartal_zlozenia.currentText()),
            zlozono=self._dzien_zlozenia.text().strip(),
            identyfikator=self._identyfikator.text().strip() or None,
            opis="Złożenie VIU-DO",
        )

    # --- wyniki ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        if id_polecenia == _POL_STAN or id_polecenia == _POL_DEKLARACJA:
            self._wynik.setPlainText(str(wynik))
        elif id_polecenia == _POL_REJESTRACJA:
            self._wynik.setPlainText("Rejestracja w OSS zapisana.")
        elif id_polecenia == _POL_KURS:
            self._wynik.setPlainText("Kurs EBC zapisany.")
        elif id_polecenia == _POL_ZLOZENIE:
            self._wynik.setPlainText(f"Złożenie VIU-DO odnotowane: wpis rejestru złożeń id={wynik}.")

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        self._wynik.setPlainText(str(wyjatek))
        pokaz_blad_domenowy(self, wyjatek)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._wynik.setPlainText("")

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._przycisk_stan.setEnabled(not zajety)
        self._przycisk_rejestracja.setEnabled(not zajety)
        self._przycisk_kurs.setEnabled(not zajety)
        self._przycisk_deklaracja.setEnabled(not zajety)
        self._przycisk_zlozenie.setEnabled(not zajety)
        if zajety:
            self._zajetosc.pokaz("Przetwarzanie…")
        else:
            self._zajetosc.ukryj()
