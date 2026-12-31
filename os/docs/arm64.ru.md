# NixithOS Next на ARM64

В этом варианте QEMU загружает ядро Linux 7.4.0 для AArch64. Процессы `ninit`, `nith`, `nit`, `nixith`, консоль и установленные программы собраны для ARM64. На подготовленной машине x86-64 используется эмуляция процессора Cortex-A72. ВМ имеет два виртуальных процессора, 640 МиБ памяти и консоль PL011. Проверок на физической плате пока нет.

## Запуск

Выполните от обычного пользователя в любом каталоге

~~~sh
~/Projects/nixith-next/preview arm64 --source
~/Projects/nixith-next/preview arm64 --check
~/Projects/nixith-next/preview arm64
~~~

Первая команда покажет [system.nith](../configs/arm64/system.nith). Вторая сверит файлы готового образа с его манифестом и проверит архитектуру и версию ядра. Это проверка целостности локального набора. Доверять манифесту можно в той же мере, что и его источнику. Последняя команда запустит ВМ. Гостю доступны только оперативная память и консоль root без пароля. Сетевой адаптер, диск и общие каталоги отсутствуют. По умолчанию все правки в госте исчезают при выключении.

В приглашении `nixith>` попробуйте

~~~sh
uname -mr
cat /proc/1/comm
nixith source
cat /etc/nixith/source/system.nith
svc snapshot
nit available
nixith plan demo
nixith apply demo
cat /run/report.log
nit list
nit verify
nixith rollback
nixith status
off
~~~

Ядро сообщает `7.4.0 aarch64`, PID 1 — `ninit`. При загрузке служба `verify-package` проверяет идентификатор системы через `rg` и открывает консоль. `hello` есть в локальном каталоге, но в исходном профиле он отсутствует.

Команда `nixith plan demo` покажет добавление `hello` и запуск `report`. Команда `nixith apply demo` применит [report.nith](../configs/arm64/report.nith). `nit` проверит и распакует архив `hello` из памяти. Затем `ninit` запустит одноразовую службу. В журнале появится `Hello, world!`. Повторный `apply demo` сохраняет номер поколения и единственную строку журнала. После `rollback` служба исчезает из графа, `hello` — из профиля. Записанные строки журнала остаются в памяти.

Для собственного изменения используйте `nixith edit`, `nixith plan` и `nixith apply`. Изменения пакетов и служб связаны журналом и выполняются по очереди. Восстановление после прерывания доступно через `nixith recover`. Команды `nit install` и `nit switch` в таком профиле требуют управления через `nixith`. За пределами ВМ ничего не устанавливается.

## Личный проект

На стенде есть готовая копия `build/arm-personal/system.nith`. В корне проекта выполните

~~~sh
./preview arm64 --config build/arm-personal/system.nith --check
./preview arm64 --config build/arm-personal/system.nith
~~~

Для отдельного проекта укажите новый каталог. Проект можно создать, проверить и запустить без сети, если архивы уже есть в кэше.

~~~sh
./nixith-vm init ~/my-arm --system aarch64-linux --optional hello
./nixith-vm packages ~/my-arm/system.nith
./nixith-vm fetch --offline ~/my-arm/system.nith
./preview arm64 --config ~/my-arm/system.nith
~~~

После редактирования на хосте команда `./nixith-vm lock ~/my-arm/system.nith` обновит `catalog.lock`. Платформа выбирается из секции `packages` с помощью `nith requests --with-system`. При необходимости выполните `./nixith-vm fetch ~/my-arm/system.nith` для загрузки недостающих пакетов. Списки приложений могут содержать дополнительные имена из [локального Nixpkgs](catalog.ru.md). В базовом образе ARM64 предусмотрены `ripgrep` и `hello`. Имена из `optional` готовятся к установке внутри ВМ.

В гостевую систему попадают только входной файл под именем `system.nith`, `catalog.lock` и пять файлов `etc`. Произвольные файлы рядом с конфигом остаются на хосте. Режим личного проекта не содержит демонстрационного `report.nith`.

Внутри личной ВМ выполните `nixith edit` и замените строку выбора пакетов

~~~nith
packages "catalog.lock" "aarch64-linux" [ripgrep, hello]
~~~

После сохранения вызовите `nixith plan`, `nixith apply`, `hello` и `nixith rollback`. Для постоянного изменения отредактируйте конфиг на хосте либо при запуске разрешите разовый экспорт.

Для хранения на хосте используйте [поколения ARM64](vm.ru.md#поколения-arm64) с командами `plan`, `apply`, `run`, `diff`, `rollback` и `pack`. Сохранённое личное поколение включает скомпилированные службы и содержимое `/etc`. Комментарии из вашего файла Nith остаются на хосте.

Если у вас уже есть проект x86-64, можно [создать копию для ARM64](catalog.ru.md#сменить-архитектуру). Например, `./nixith-vm retarget configs/console/system.nith ~/my-arm-copy --system aarch64-linux --no-nix`.

## Сохранить изменения из гостя

Выполните на хосте. Укажите имя **нового** каталога в уже существующей папке.

~~~sh
~/Projects/nixith-next/preview arm64 --export ~/arm-report
~~~

В гостевой консоли выполните

~~~sh
nixith apply demo
cat /run/report.log
nixith export demo
off
~~~

После сообщения `Saved` откройте результат

~~~sh
~/Projects/nixith-next/preview arm64 --config ~/arm-report/system.nith
~~~

Служба `report` теперь запустится при загрузке. Команда `cat /run/report.log` покажет `Hello, world!`. Это личная копия без `report.nith` и без порта. Чтобы отправить следующую правку, запустите `preview arm64 --config ~/arm-report/system.nith --export ~/arm-next` и используйте `nixith edit`, `nixith plan`, `nixith apply`, `nixith export` и `off`.

В режиме `--export` ВМ получает отдельный порт virtio через MMIO. За сеанс можно передать один снимок применённой конфигурации. Хост проверяет архитектуру, список пакетов и план служб, затем сохраняет текст и шесть исходных файлов проекта. Если не запросить отправку или выключить гостя до финального сообщения, каталог не появится. [Правила передачи и ограничения](system.ru.md#сохранить-результат-на-хосте) те же, что и на x86-64. [Подготовка ядра и клиента](arm64-build.ru.md#сборка-для-экспорта).

## Передать один файл

Готовый пример `build/nixith-arm64-7.4.pyz` занимает 26 982 903 байта. Файл содержит конфиги из Git, гостевые программы и образы. Для запуска нужны Linux с `/proc` и `memfd`, Python 3.11 или новее и `qemu-system-aarch64` в `PATH`. Путь к QEMU можно передать в `QEMU_AARCH64`. Nix, Rust, исходный проект и доступ к сети при запуске не требуются.

Это исполняемый архив Python. Сверьте его контрольную сумму с полученной от доверенного отправителя **до** запуска, в том числе перед `--check`. SHA-256 подготовленного файла

~~~text
f8fad41086e8cf95cb5c4c215de6bfed7c357d4ee43c426aab20e225703970cf
~~~

В каталоге с полученным файлом выполните

~~~sh
sha256sum nixith-arm64-7.4.pyz
python3 -I nixith-arm64-7.4.pyz --check
python3 -I nixith-arm64-7.4.pyz
~~~

На рабочей машине QEMU располагается в отдельном каталоге. Для запуска файла из корня проекта в Fish или Bash используйте

~~~sh
env QEMU_AARCH64="$PWD/build/arm-toolchain/qemu/qemu-system-aarch64" python3 -I build/nixith-arm64-7.4.pyz
~~~

Архив передаёт QEMU проверенные файлы через закрытые от записи дескрипторы памяти. При сборке `make arm64-demo ARM64_DEMO=build/my-arm64.pyz` проект берёт примеры из текущего коммита. `make check-arm64-demo ARM64_DEMO=build/my-arm64.pyz` сравнивает манифест с локальной сборкой, проверяет блокировку записи и проводит весь сценарий в новой ВМ.

## Сборка из локальных входов

Проект использует две архитектуры. Хостовые `nith`, `ninit --check` и `nit` проверяют конфигурацию, подписи и файлы, не запуская программы гостя. Тип машины ELF и пути к загрузчику проверяются статически. Гость проверяет выбранный профиль командой `nit verify`. Все пакеты закреплены в [catalog.lock](../configs/arm64/catalog.lock) и используют тот же срез Nixpkgs, что и пример x86-64. Ключ каталога демонстрационный.

Сборка [ядра и заголовков](../kernel/README.ru.md#arm64-для-qemu-virt) использует тот же архив Linux 7.4.0, что и x86-64. [Кросс-компилятор программ](../tools/arm64_programs.py) работает с локальными `binutils`, `sysroot` Rust 1.99.1, `glibc-headers`, `kernel/include` и `lib`. Проект не использует хостовые заголовки ядра для гостевого адаптера C. Статический BusyBox в `guest/busybox` предоставляет оболочку и команды начальной загрузки. Процессом PID 1 остаётся `ninit`.

Как получить набор из двенадцати закреплённых архивов с помощью `nit`, описано в [инструкции для сборщика](arm64-build.ru.md).

Для готового набора `build/arm-toolchain` используйте Bash в корне проекта. Примеры ниже создают **новые** каталоги. На рабочем компьютере уже подготовлены `build/arm-programs` и `build/arm64`.

~~~sh
source build/local-env.sh
make arm64-programs ARM64_PROGRAMS=build/my-arm-programs
make arm64 ARM64_PROGRAMS=build/my-arm-programs ARM64=build/my-arm
make check-arm64 ARM64=build/my-arm
NIXITH_ARM64=build/my-arm ./preview arm64
~~~

При отсутствии архивов пакетов отдельная команда `make fetch-arm64` запросит только недостающие записи и файлы. Сборка и запуск работают без загрузок. Команда `./preview arm64 --rebuild` использует текущие конфиги, подготовленные программы и временный каталог. Изменения сохранённого образа при этом исключены. Для внешнего QEMU задайте `QEMU_AARCH64`. Параметр `--tcg` включает программную эмуляцию и на ARM64.

Для сравнения [профиль cross](cross.ru.md) загружает x86-64 и запускает через qemu-user только отдельные программы ARM64.
