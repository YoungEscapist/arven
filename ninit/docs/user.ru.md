# Пользовательские сеансы ninit

Один экземпляр `ninit --user ИМЯ` запускает цель `boot` и её службы от имени обычного пользователя. До запуска менеджера `nith` компилирует входной файл с [импортами](modules.ru.md). Для работы нужны Linux, доступный `/proc`, каталог сеанса и исполняемые файлы из плана. Службы s6 и доступ к системному сокету не требуются.

Для описания личных служб вместе с программами из Nixpkgs используйте [профиль Nith](packages.ru.md#личный-профиль). Команда `nith profile` создаёт каталог с планом служб, выбранным `nit.lock` и исходником для конкретной архитектуры.

## Два сеанса

Следующий пример для sh или bash запускает два частных менеджера в новом временном каталоге. В каждом есть одноимённая служба worker. Для проверки не нужны права администратора. Команды выполняются из корня проекта после `make`.

```sh
(
    set -eu
    umask 077
    XDG_RUNTIME_DIR=$(mktemp -d)
    export XDG_RUNTIME_DIR
    program=$(command -v sleep)
    printf 'service worker { exec = ["%s", "120"] }\ntarget boot { requires = [worker] }\n' \
        "$program" > "$XDG_RUNTIME_DIR/user.nith"

    for session in work test; do
        build/nith compile "$XDG_RUNTIME_DIR/user.nith" "$XDG_RUNTIME_DIR/ninit-$session"
    done
    build/ninit --user work &
    left=$!
    build/ninit --user test &
    right=$!
    trap 'kill "$left" "$right" 2>/dev/null || true' EXIT
    for session in work test; do
        while ! test -S "$XDG_RUNTIME_DIR/ninit-$session/ctl"; do
            kill -0 "$left" && kill -0 "$right" || exit 1
            sleep 0.05
        done
        build/ninitctl --user "$session" snapshot
    done

    build/ninitctl --user work stop worker
    build/ninitctl --user test status worker
    build/ninitctl --user work start boot
    build/ninitctl --user work shutdown
    wait "$left"
    build/ninitctl --user test shutdown
    wait "$right"
    trap - EXIT
    printf 'Планы остались в %s\n' "$XDG_RUNTIME_DIR"
)
```

Снимки содержат `user@work` и `user@test`. PID процессов worker различаются. Остановка worker в work остановит зависимую цель boot в этом сеансе. В test служба останется запущенной. Команда `shutdown` ждёт принятия запроса. Для подтверждения завершения менеджера в примере используется `wait`.

## Управление сеансом с фиксированным планом

- Имя сеанса содержит от 1 до 64 символов. В начале разрешены латинские буквы, цифры и подчёркивание. Далее разрешены также точка и дефис.
- В обычном графическом сеансе используйте уже установленный `XDG_RUNTIME_DIR`. Оба каталога, `$XDG_RUNTIME_DIR` и `$XDG_RUNTIME_DIR/ninit-ИМЯ`, должны принадлежать пользователю и быть закрыты для остальных. Используйте права 0700 и абсолютный путь без символических ссылок и переходов к родителю.
- В каталоге менеджера нужны обычные файлы `plan` и `dispatch` с одной жёсткой ссылкой, принадлежащие пользователю. Запись для группы и остальных запрещена. Менеджер удерживает блокировку каталога, а сокет `ctl` создаётся с правами 0600. Повторный запуск в занятом каталоге завершится ошибкой. Оставшийся после аварии сокет без слушателя менеджер удаляет перед запуском. Живой слушатель, чужие файлы и ссылки вызывают отказ.
- `ninitctl --user ИМЯ` проверяет сокет и адресует запрос по имени сеанса и идентификаторам устройства и каталога. Одновременный выбор `--user` и `-p` запрещён. Для чтения плана доступна команда `build/nith plan --socket "$XDG_RUNTIME_DIR/ninit-work/ctl" user.nith`. Снимок с полными аргументами может содержать чувствительные данные.
- Поддерживаются status, list, snapshot, start, stop, restart, hold, release и [проверка ревизии](runtime.ru.md). После перезапуска менеджера нужен свежий снимок. Для замены плана штатно завершите сеанс, скомпилируйте новый план в пустое место и запустите менеджер снова с нужным именем. Команды rescan и nith apply в этом режиме отклоняются.
- SIGINT и SIGTERM запускают остановку локальных служб. SIGHUP, SIGUSR1 и SIGUSR2 игнорируются. Команды poweroff, halt и reboot отклоняются. Менеджер не меняет состояние питания машины.

## Поколения пользовательского сеанса

Чтобы менять службы без перезапуска самого менеджера, создайте каталог через `nith init-state` и явно укажите `--generations`. Пример рассчитан на обычного пользователя после `make`. Выполните в Bash из корня проекта.

~~~sh
(
    set -eu
    umask 077
    XDG_RUNTIME_DIR=$(mktemp -d)
    export XDG_RUNTIME_DIR
    state="$XDG_RUNTIME_DIR/ninit-work"
    printf 'target boot {}\n' >"$XDG_RUNTIME_DIR/first.nith"
    printf 'target extra {}\ntarget boot { requires = [extra] }\n' >"$XDG_RUNTIME_DIR/second.nith"
    build/nith init-state "$XDG_RUNTIME_DIR/first.nith" "$state"
    build/ninit --user work --generations &
    manager=$!
    trap 'kill "$manager" 2>/dev/null || true' EXIT
    until test -S "$state/ctl"; do kill -0 "$manager"; sleep 0.05; done
    build/nith plan --socket "$state/ctl" "$XDG_RUNTIME_DIR/second.nith"
    build/nith apply --state "$state" "$XDG_RUNTIME_DIR/second.nith"
    build/ninitctl --user work status extra
    build/nith rollback --state "$state"
    build/ninitctl --user work shutdown
    wait "$manager"
    trap - EXIT
    printf 'Состояние и исходники остались в %s\n' "$XDG_RUNTIME_DIR"
)
~~~

В заголовке снимка будут имя и идентификатор каталога `user@work:DEV.INO`. Клиент проверяет, что `--state` указывает на каталог `ninit-work` в том же `XDG_RUNTIME_DIR`. В запросах, меняющих службы, передаются эта метка и ожидаемая ревизия. Если клиент оборвался, в том же окружении выполните `nith recover --state "$state"`. При следующем запуске менеджер читает выбранное поколение из `current`. Порядок отката описан в [руководстве по журналу](apply.ru.md).

Для совместного восстановления пакетов и служб запускайте `build/ninit --user work --generations --defer-boot`. Менеджер загрузит план и откроет сокет управления, а все службы останутся остановленными. Сначала восстановите пакеты и журнал через координатор. Во время восстановления `nith` видит `boot` в снимке как удерживаемый в состоянии `down`. Он может вернуть прежнее поколение без автоматического запуска служб. Отложенный запуск сохраняется и при смене графа. При успешной проверке выполните `build/ninitctl --user work start boot`. Если проверить состояние не получилось, сохраните журнал и разберитесь с ошибкой до запуска служб. Параметр `--defer-boot` доступен для `--generations`. Отложенный запуск снимается при запуске `boot`. У него нет таймера. `release` по-прежнему действует только на явные временные удержания. До восстановления не отдавайте отдельные команды запуска служб, менеджер принимает их и в этом режиме.

Настройки и программы остаются в пределах прав пользователя. Менеджер удерживает блокировку каталога `generations` весь сеанс. Клиент блокирует каталог самого сеанса только на время операции. На фиксированном плане и в каталоге поколений используются разные команды создания. Менеджер откажет при попытке перепутать эти режимы.

## Границы

Разные сеансы одного UID разделяют права этого пользователя. Проверки путей, блокировки и адресация защищают от ошибочного выбора сеанса. Владелец всё равно может изменять свои файлы, обращаться к сокету по явному пути и сигнализировать своим процессам. Запускайте только доверенные планы и программы. Для корректного завершения выбирайте `shutdown`. SIGKILL не позволяет менеджеру остановить дочерние службы, при следующем запуске они не будут автоматически приняты под управление.

Менеджер перед запуском служб сохраняет из окружения только HOME, PATH, USER, LOGNAME, SHELL, LANG, LC_ALL, XDG_RUNTIME_DIR, XDG_CONFIG_HOME, XDG_DATA_HOME, XDG_CACHE_HOME, XDG_STATE_HOME, DISPLAY, WAYLAND_DISPLAY, XAUTHORITY и DBUS_SESSION_BUS_ADDRESS. Переменные наподобие SSH_AUTH_SOCK исключаются. Это ограничение наследования не препятствует доступу программы к файлам пользователя.

В `make check` входят `tests/user.py` и `tests/user_generations.py`. Для проверки восстановления собирается также отдельный `nith-interrupt`. Для полного сценария запускайте её от обычной учётной записи. При запуске от root проверяется только отказ режима `--user`.
