"""Proxy wyjścia workera.

Jedyna droga procesów księgowości do internetu. Worker, timery i wrapper CLI
działają we wspólnej prywatnej przestrzeni sieciowej `/run/netns/eliczydlo`
(sam loopback, bez portów hosta). Na jej 127.0.0.1:3129 słucha mostek
`eliczydlo-proxy-most` (`systemd-socket-proxyd`), który przekazuje połączenia
na gniazdo unix tego proxy; `httpx` i `rclone` łączą się przez
`HTTPS_PROXY=http://eliczydlo:<hasło>@127.0.0.1:3129`
(`klienci.sesja.ustaw_proxy_z_poswiadczen`). Proces działa jako unit
`eliczydlo-proxy.service` aktywowany gniazdem `eliczydlo-proxy.socket`,
osobny użytkownik, bez dostępu do danych.

Pakiet jest samodzielny: wyłącznie biblioteka standardowa, żadnego importu
z `eliczydlo.*` (reguła 18 testu architektury). Proxy nie czyta configu ani
bazy, więc nie ma czego z nich wynieść.
"""
