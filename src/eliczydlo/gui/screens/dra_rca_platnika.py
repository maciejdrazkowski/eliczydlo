"""Ekran „Płace > DRA i RCA płatnika” — tor obu ksiąg (spółka i JDG z pracownikami).

Ekran jest tylko oprawą panelu `gui/dialogi_dra_rca.PanelDraRcaPlatnika`, tego samego co na
Podatkach (JDG). Wymóg, plik KEDU, odnotowanie, wpłata, nkup i QR liczą usługi; okno niczego
nie liczy. Odpowiednik na stronie: `web/trasy/dra_rca_platnika.py`.
"""

from __future__ import annotations

from PySide6.QtWidgets import QWidget

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.dialogi_dra_rca import PanelDraRcaPlatnika
from eliczydlo.gui.powloka import naglowek_ekranu
from eliczydlo.gui.uklady import uklad_przewijany
from eliczydlo.gui.watek_bazy import WatekBazy


class EkranDraRcaPlatnika(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self.panel = PanelDraRcaPlatnika(cfg, watek, miejsce="place")

        # Panel z wydrukiem bywa wyższy niż okno, więc treść przewija się w obszarze.
        uklad_tresci = uklad_przewijany(self)
        uklad_tresci.addWidget(naglowek_ekranu("Płace — DRA i RCA płatnika"))
        uklad_tresci.addWidget(self.panel)
        uklad_tresci.addStretch()

    def ustaw_okres(self, okres: str) -> None:
        """Miesiąc z nagłówka okna wchodzi do panelu. Sam zapis nie czyta; odczyt zleca `odswiez`."""
        self.panel.ustaw_okres(okres)

    def odswiez(self) -> None:
        """Nieobecności za miesiąc z nagłówka: okno woła to na widocznym ekranie albo przy wejściu."""
        self.panel.odswiez()
