# Службы обычного пользователя

Запустите из Fish или Bash от обычного пользователя

~~~sh
~/Projects/nixith-next/preview user
~~~

По умолчанию используется архитектура этого компьютера. Чтобы увидеть тот же пример для ARM64, запустите `~/Projects/nixith-next/preview user --system aarch64-linux`. Явный выбор x86-64 — `--system x86_64-linux`.

Откроется одноразовая ВМ Linux 7.4.0 с консолью `demo`. Вход автоматический, без пароля. Сети, диска, общих каталогов и перенаправления портов у этой ВМ нет. По умолчанию все изменения пропадут при выключении. Чтобы сохранить файлы между запусками, укажите `--home ~/my-demo-home` и перед выключением вызовите `home save`. [Инструкция по снимкам](home.ru.md). Это опытный режим для QEMU с одним пользователем без аутентификации.

Чтобы управлять программами и службами вместе, откройте [личный профиль](profile.ru.md) через `preview user --packages`. Дальше описан базовый режим `preview user`.

## Попробовать за минуту

Введите в приглашении `nixith>`

~~~sh
id
pwd
svc list
svc source
cat services.nith
svc plan demo
svc apply demo
cat greeting.log
svc status greeting
svc rollback
svc list
off
~~~

В начале работает `worker`. Команда `svc plan demo` показывает добавление `greeting`. После применения служба запускает `hello` из Nixpkgs и записывает `Hello, world!` в ваш домашний каталог. Изменения касаются личных служб. Системный менеджер PID 1 и его консоль продолжают работать. У `worker` остаётся прежний PID, что можно проверить через `svc snapshot`.

Команда `svc rollback` возвращает предыдущее поколение служб. Созданные ими файлы, в том числе `greeting.log`, остаются до выключения ВМ. При обрыве `svc apply` воспользуйтесь `svc recover`.

## Изменить свой файл

Вызовите `svc edit` для редактирования `/home/demo/services.nith`. Для примера добавьте службу `timer` и включите её в зависимости `boot`. Полный текст файла

~~~text
service worker {
    exec = ["/bin/busybox", "sleep", "86400"]
}

service timer {
    exec = ["/bin/busybox", "sleep", "3600"]
}

target boot { requires = [worker, timer] }
~~~

В vi сохраните файл через `Esc` и `:wq`, затем выполните

~~~sh
svc plan
svc apply
svc status timer
svc rollback
~~~

После отката текущий черновик остаётся в редакторе. Пример `demo` читается из отдельного файла. Обёртка `svc` берёт для применения копию одного файла Nith и сверяет ревизию менеджера. Для проектов с импортами используйте напрямую `nith plan --socket "$XDG_RUNTIME_DIR/ninit-demo/ctl" ФАЙЛ` и `nith apply --state "$XDG_RUNTIME_DIR/ninit-demo" ФАЙЛ`.

## Два уровня управления

- [Системный конфиг](../configs/console/user.nith) задаёт пакеты и службы на языке Nith. Процессы `session` и `console` получают UID и GID 1000, домашний каталог `/home/demo`, отдельное окружение и `isolation = basic`.
- [Начальный план](../configs/user/services.nith) и [пример](../configs/user/greeting.nith) написаны на том же языке. Экземпляр `ninit --user demo --generations` управляет службами пользователя. Его состояние и сокет лежат в `/run/user/1000/ninit-demo`. В этом профиле `svc` адресуется только к личному менеджеру.
- Пользователь может читать системный проект в `/etc/nixith/source/system.nith`, запускать `hello`, `rg` и читать каталог через `nit list`. Запись в `/etc` и обращение к `/run/ninitctl` запрещены. Запущенные программы имеют доступ к файлам самого `demo`. В пределах этого UID нет изоляции программ друг от друга.
- Для `off` и выхода из оболочки предусмотрен отдельный канал `/run/logout`. Системная служба ждёт одного события, после которого запрашивает штатное выключение гостя. Она не исполняет введённый пользователем текст.

## Один файл для друга

Описанный ниже архив `nixith-user-7.4.pyz` открывает одноразовый сеанс. В нём нет команд `home`. Для сохранения файлов используйте [отдельный архив nixith-home-7.4.pyz](home.ru.md#один-файл-для-друга).

Для двух архитектур достаточно файла `build/nixith-user-7.4.pyz` размером 65 939 807 байт. Нужен Linux с Python 3.11 или новее и QEMU для выбранной архитектуры. По умолчанию используются `qemu-system-x86_64` или `qemu-system-aarch64`. Пути можно указать через `QEMU` и `QEMU_AARCH64`.

Архив содержит исполняемый код. Перед запуском сверьте `sha256sum nixith-user-7.4.pyz` с контрольной суммой из доверенного источника. У образца от 29 декабря 2026 года получено

~~~text
71210366b7c7f0d2cb455c793948ec5576a9f8aaaaa29c4b2efb5e2f91b7d501
~~~

Проверка содержимого и запуск от обычного пользователя

~~~sh
python3 -I nixith-user-7.4.pyz --check
python3 -I nixith-user-7.4.pyz
~~~

Для отдельного запуска ARM64 на x86-64 выполните `python3 -I nixith-user-7.4.pyz --system aarch64-linux`. Для программной эмуляции есть `--tcg`. Доступны те же `svc`, `commands` и `off`. Встроенный `--check` сверяет содержимое архива с его описанием. Независимой подписи у архива пока нет.

## Для разработчика

`./preview user --source` показывает системный конфиг хоста. `./preview user --check` проверяет сохранённый образ, а `--tcg` включает программную эмуляцию. Для запуска готового образа нужны Linux с Python 3.11+ и QEMU выбранной архитектуры.

В каталоге проекта из Bash после подготовки [локальных входов](../README.md) выполните

~~~sh
source build/local-env.sh
make user USER_VM=build/another-user
make check-user-policy USER_VM=build/another-user
make check-user USER_VM=build/another-user
make check-user-tcg USER_VM=build/another-user
~~~

Сборщик требует новый каталог назначения. Используйте `NIXITH_USER="$PWD/build/another-user" ./preview user` для отдельной сборки. Файлы `ninit` и `nith` компилируются в `build/user-bin`. Бинарники ранних замеров в соседнем репозитории сохраняются.

Для ARM64 подготовьте [комплект сборки](arm64-build.ru.md) с ядром Linux 7.4.0, заголовками и подписанными пакетами `hello` и `ripgrep` для AArch64. Для новой пары изображений используйте, например,

~~~sh
make user-arm64-tools USER_ARM_BIN=build/another-arm-programs
make user-arm64 USER_ARM_BIN=build/another-arm-programs USER_ARM64=build/another-arm
make check-user-arm64 USER_ARM64=build/another-arm
make user-demo USER_VM=build/another-user USER_ARM64=build/another-arm USER_DEMO=build/another.pyz
make check-user-demo USER_DEMO=build/another.pyz
~~~

Путь к инструментам задаётся через `ARM64_TOOLS`. Для запуска другой сборки укажите `NIXITH_USER_ARM64`. В ARM64-образе используется `ttyAMA0`, а на x86-64 — `ttyS0`. Выбор из двух пакетов переносит `nith retarget` после записи имён из `apps.lock` в явном виде. Сборщик сверяет совпадение имён и ревизии для обоих вариантов, а при упаковке проверяет скрипты, конфиги и планы служб по сохранённой в Git версии.

29 декабря 2026 года пройдены KVM и TCG на x86-64, а также TCG на ARM64. Из одного архива обе системы запускались из пустого каталога. ВМ подтвердила UID, GID, отсутствие дополнительных привилегий и запрет доступа к системному сокету. Проверены оба примера, отказ при некорректной конфигурации, сохранение PID при смене графа и выключение. Rattle сверил порядок зависимостей системного графа и двух пользовательских, а также четыре перехода между пользовательскими планами.
