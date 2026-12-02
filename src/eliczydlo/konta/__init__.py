"""Magazyn strony `web.db`.

Konta, sesje, jednorazowe tokeny operacji i dziennik logowań leżą w
osobnym pliku, nie w bazie księgowej: kopia zapasowa, przeniesienie i
migracje księgi ich nie dotyczą, a proces strony nie potrzebuje do nich
`sqlite3` poza tym pakietem (reguła 11).
"""
