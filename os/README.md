# Arven Linux · Система

[Главная страница](../README.ru.md) · [Установка в ВМ](docs/results/workstation-7.4/system-arven.ru.md) · [Конфигурация Rune](configs/console/arven.rune)

Актуальная альфа использует Linux 7.4.0, ninit, Brush и команду `arven`. Установка выполняется вручную из консоли Brush. Откройте `guide ru` и проверьте настройки в `/run/install.rune`. Дальнейшие разделы описывают историю разработки и отдельные испытательные сборки. Старые имена файлов и команд в примерах сохранены для воспроизведения этих опытов.

## Архив разработки NixithOS Next

Локальный прототип самостоятельной системы для x86-64 и ARM64 на Linux 7.4.0. Из одного файла Nith собираются план служб, список пакетов и содержимое `/etc`. Вариант по умолчанию использует ninit. Для общего подмножества служб можно выбрать dinit.

**Текущая версия предназначена для изолированных виртуальных машин.** Не подключайте к ним физические диски, порты или каталоги хоста. Тестовые ключи каталога и контрольные суммы ISO предназначены для разработки.

## Установка с единым конфигом

В [System r21](docs/results/workstation-7.4/system-r21.ru.md) команда `doas-rs audit-self --request` [проверяет один запрос через Rust и Rattle](docs/access.ru.md#проверка-одной-команды-в-system-r21). Можно сразу узнать, изменится ли ответ для конкретной команды после правки `system.access`. Команда из запроса не запускается. Повышение прав отключено.

~~~sh
./preview workstation --edition system-r21 --check
./preview workstation --edition system-r21 --vm next-r21
~~~

В [System r20](docs/results/workstation-7.4/system-r20.ru.md) нажмите **F3** на приветствии или перед выбором диска. В [обзоре](docs/results/workstation-7.4/system-r20/inventory-ru.png) видно, какие диски подходят по параметрам и почему остальные пропущены. Содержимое диска мастер проверяет после выбора. Для сборки используется тот же [проект Nith с Brush](configs/console/next-r19.nith), что и в r19.

~~~sh
./preview workstation --edition system-r20 --check
./preview workstation --edition system-r20 --vm next-r20
~~~

В [System r19](docs/results/workstation-7.4/system-r19.ru.md) запись `shell = brush` в [`system.setup`](configs/console/next-r19.nith) выбирает оболочку для консоли и терминала Foot. Поле `utilities` отвечает за команды внутри неё. Обе настройки видны [перед подтверждением записи](docs/results/workstation-7.4/system-r19/review.png) и в [установленной системе](docs/results/workstation-7.4/system-r19/shell.png). Проверка `doas-rs audit-self` теперь ограничивает обе сверки Rattle общими 15 секундами.

~~~sh
./preview workstation --edition system-r19 --check
./preview workstation --edition system-r19 --vm next-r19
~~~

В [System r18](docs/results/workstation-7.4/system-r18.ru.md) обычный пользователь получает [Brush 0.5.0 в Foot](docs/results/workstation-7.4/system-r18/brush-foot.png) и в текстовой консоли. Личные настройки читаются из `~/.brushrc`. Вход `safe` пропускает их и открывает `/bin/sh`. [Как собрать образ и выбрать оболочку](docs/workstation-system.ru.md#оболочка-brush-в-system-r18).

~~~sh
./preview workstation --edition system-r18 --check
./preview workstation --edition system-r18 --vm next-r18
~~~

Для новых ВМ `./preview workstation` выбирает первый доступный комплект из r19, r18 и исходной Workstation. Для старых именных ВМ сохраняется выбор по образцу EFI. При повторном запуске указывайте то же имя ВМ и тот же выпуск. Откройте `nixith system doctor --ru` для проверки системы. Команды `echo "$SHELL"` и `echo "$BRUSH_VERSION"` показывают оболочку и её версию. Образ предназначен для испытаний в отдельной ВМ.

[System r17](docs/results/workstation-7.4/system-r17.ru.md) расширяет набор uutils до 90 команд. Среди шести новых есть `dd` и `hostname`. В [20 примерах Nith](docs/results/workstation-7.4/system-r17-projects.ru.md) можно выбрать только нужные утилиты. Для `dd` доступны [замеры на 7 байтах и 64 МиБ](docs/uutils-checks.ru.md#копирование-через-dd-в-system-r17).

~~~sh
./preview workstation --edition system-r17 --source
./preview workstation --edition system-r17 --check
./preview workstation --edition system-r17 --vm next-r17
~~~

[System r16](docs/results/workstation-7.4/system-r16.ru.md) добавляет [проверку установленной системы на русском](docs/results/workstation-7.4/system-r16/doctor-ru.png). В госте выполните `nixith system doctor --ru`. Команда показывает, как загружена система, совпадают ли правила с проектом Nith и согласованы ли поколения пакетов и служб. В режиме восстановления она отдельно помечает временный профиль.

~~~sh
./preview workstation --edition system-r16 --source
./preview workstation --edition system-r16 --check
./preview workstation --edition system-r16 --vm next-r16
~~~

[System r15](docs/results/workstation-7.4/system-r15.ru.md) показывает, [для каких команд и аргументов изменится решение](docs/results/workstation-7.4/system-r15/listed.png). В госте выполните `doas-rs audit-self --changes --between-nith a.nith b.nith`. Без `--changes` в сводке нет команд и аргументов. Сравнение не меняет права и не выполняет команды.

~~~sh
./preview workstation --edition system-r15 --source
./preview workstation --edition system-r15 --check
./preview workstation --edition system-r15 --vm next-r15
~~~

[System r14](docs/results/workstation-7.4/system-r14.ru.md) позволяет заранее увидеть, как изменение `system.access` затронет ваш логин. Команда [`doas-rs audit-self --between-nith a.nith b.nith`](docs/access.ru.md#сравнение-двух-политик-в-system-r14) сверяет решения Rust и Rattle. Правила из файлов остаются предложениями. Образ использует тот же проект Nith и те же 84 команды uutils, что и r13.

~~~sh
./preview workstation --edition system-r14 --source
./preview workstation --edition system-r14 --check
./preview workstation --edition system-r14 --vm next-r14
~~~

[System r13](docs/results/workstation-7.4/system-r13.ru.md) добавляет пять команд uutils и переносит [проект из r12](docs/workstation-system.ru.md#перенос-команд-в-system-r13). В госте `nixith system tools legacy/next.nith` покажет разницу. Команда `nixith system tools --use-image legacy/next.nith updated` создаст новый проект с выбором команд из образа. Доступны [19 примеров](docs/results/workstation-7.4/system-r13-projects.ru.md).

~~~sh
./preview workstation --edition system-r13 --source
./preview workstation --edition system-r13 --check
./preview workstation --edition system-r13 --vm next-r13
~~~

[System r12](docs/results/workstation-7.4/system-r12.ru.md) позволяет выбрать [восемь дополнительных программ](docs/results/workstation-7.4/system-r12/all.png) к базовым `hello` и `ripgrep`. Ядро Linux 7.4.0, PID 1 — ninit. Для переноса всех отметок в новый проект выполните в госте `nixith system save --draft --all transfer`. [Как устроен перенос](docs/workstation-system.ru.md#все-восемь-отметок-в-system-r12) и [18 примеров](docs/results/workstation-7.4/system-r12-projects.ru.md).

~~~sh
./preview workstation --edition system-r12 --source
./preview workstation --edition system-r12 --check
./preview workstation --edition system-r12 --vm next-r12
~~~

[System r11](docs/results/workstation-7.4/system-r11.ru.md) добавляет [выбор личных пакетов](docs/workstation-system.ru.md#выбор-личных-пакетов-в-system-r11) в консоли и Foot. В установленной ВМ выполните `nixith packages`. Пробел меняет отметку, Enter проверяет все правки, F10 сохраняет `~/profile.nith`. Для активации просмотрите `nixith plan` и выполните `nixith apply`.

~~~sh
./preview workstation --edition system-r11 --source
./preview workstation --edition system-r11 --check
./preview workstation --edition system-r11 --vm next-r11
~~~

[System r10](docs/results/workstation-7.4/system-r10.ru.md) принимает [адрес IPv4, шлюз и DNS из Nith](docs/workstation-system.ru.md#сеть-в-system-r10). Для первой установки в [исходном проекте](configs/console/next-network.nith) выбраны DHCP, консоль и 79 команд uutils. Среди [двенадцати примеров](docs/results/workstation-7.4/system-r10-projects.ru.md) есть два проекта IWC с ручным подключением и фиксированным адресом.

~~~sh
./preview workstation --edition system-r10 --source
./preview workstation --edition system-r10 --check
./preview workstation --edition system-r10 --vm next-r10
~~~

В гостевой системе `nixith system save --installed mine` сохранит настройки установки. Если в мастере выбран статический адрес, для его переноса нужна явная команда `nixith system save --installed --include-ipv4 mine`. Адреса будут видны в файлах и собранном из них образе. Сравнить копию с текущей установкой можно командой `nixith system plan --installed mine/next.nith`.

В [System r9](docs/results/workstation-7.4/system-r9.ru.md) можно сохранить [выбор из своего черновика](docs/workstation-system.ru.md#сохранить-выбор-из-личного-черновика) в новый проект для установщика. Внутри ВМ команда `doas-rs audit-self` [сверяет решения Rust и Rattle](docs/access.ru.md#сверка-правил-в-установленной-системе) для вашего UID без запроса пароля.

~~~sh
./preview workstation --edition system-r9 --source
./preview workstation --edition system-r9 --check
./preview workstation --edition system-r9 --vm next-r9
~~~

Команда `nixith system save --draft travel` создаёт каталог с четырьмя файлами. `nixith system plan --installed travel/next.nith` сравнивает его с выбором мастера. Для личного профиля учитываются только отметки `fd`, `jq` и `tree`.

[System r8](docs/results/workstation-7.4/system-r8.ru.md) позволяет [перенести выбор пакетов из проекта в личный черновик](docs/workstation-system.ru.md#изменить-пакеты-в-своём-черновике). В госте сохраните выбор мастера командой `nixith system save --installed mine` и отредактируйте `personal` в `mine/next.nith`. Посмотрите результат через `nixith system packages --draft mine/next.nith`. Команда `nixith system packages --stage mine/next.nith` запишет изменение в `~/profile.nith`. Перед `nixith apply` проверьте весь личный профиль через `nixith plan`.

[System r7](docs/results/workstation-7.4/system-r7.ru.md) предлагает [личные пакеты при первом входе](docs/workstation-system.ru.md#пакеты-при-первом-входе). В [проекте выпуска](configs/console/next-personal.nith) `personal = [fd, jq]` задаёт начальные галочки мастера. Для автономной установки доступны все восемь комбинаций `fd`, `jq` и `tree`.

~~~sh
./preview workstation --edition system-r7 --source
./preview workstation --edition system-r7 --check
./preview workstation --edition system-r7 --vm next-r7
~~~

Чтобы оставить профиль черновиком, при первом входе нажмите Enter. В консоли сохраните выбор мастера через `nixith system save --installed mine` и посмотрите план командой `nixith system packages mine/next.nith`. Для активации `~/profile.nith` проверьте `nixith plan` и выполните `nixith apply`.

[System r6](docs/results/workstation-7.4/system-r6.ru.md) позволяет [сравнить два проекта и попробовать команды в дочерней оболочке](docs/workstation-system.ru.md#сравнение-и-временная-оболочка). В [конфигурации выпуска](configs/console/next-utilities.nith) 74 команды uutils. В [примерах](docs/results/workstation-7.4/system-r6-projects.ru.md) есть минимальный вариант из `cat`, `dir` и `expr`.

~~~sh
./preview workstation --edition system-r6 --source
./preview workstation --edition system-r6 --check
./preview workstation --edition system-r6 --vm next-r6
~~~

В госте сохраните выбранные в установщике настройки командой `nixith system save --installed mine` и проверьте копию через `nixith system plan --installed mine/next.nith`. После редактирования запустите `nixith system shell mine/next.nith`. Команда `exit` вернёт исходный PATH. Правки файлов сохранятся.

[System r5](docs/results/workstation-7.4/system-r5.ru.md) сохраняет выбор между uutils и BusyBox в [проекте Nith](docs/workstation-system.ru.md#выбор-утилит-для-оболочки). Начальный конфиг — [next-shell.nith](configs/console/next-shell.nith). В установленной ВМ выполните `nixith system save --installed mine` с новым именем каталога и `nixith system plan mine/next.nith`. Для своего логина можно [сравнить примеры doas-rs, sudo-rs и отключённых правил](docs/access.ru.md#три-варианта-для-одного-логина) без выдачи прав.

~~~sh
./preview workstation --edition system-r5 --source
./preview workstation --edition system-r5 --check
./preview workstation --edition system-r5 --vm next-r5
~~~

[System r4](docs/results/workstation-7.4/system-r4.ru.md) добавляет [сравнение правил двух проектов](docs/access.ru.md#сравнить-два-предложения-после-смены-логина) и [пять команд uutils](docs/uutils-checks.ru.md#каталоги-имена-и-страницы). После смены логина в установщике можно сравнить решения для одной команды под своим именем. Симулятор `doas-rs` не запрашивает пароль и не выдаёт права.

~~~sh
./preview workstation --edition system-r4 --source
./preview workstation --edition system-r4 --check
./preview workstation --edition system-r4 --vm next-r4
~~~

В [System r3](docs/results/workstation-7.4/system-r3.ru.md) можно [проверить правила прямо из Nith](docs/access.ru.md#проверить-один-файл-nith). В подготовленном дереве проекта запустите `./preview workstation --edition system-r3 --vm next-r3` с новым именем ВМ. В консоли гостя выполните `doas-rs example-self >mine.nith` в папке без такого файла, затем `doas-rs preview-self --nith mine.nith -- /bin/id -u`. Симулятор оставляет ваши права без изменений.

[System r2](docs/results/workstation-7.4/system-r2.ru.md) загружается на Linux 7.4.0 с ninit. В [одном проекте Nith](docs/workstation-system.ru.md) собраны начальные настройки установщика, службы, правила доступа и список команд uutils. На подготовленной машине выполните от обычного пользователя

~~~sh
./preview workstation --edition system --source
./preview workstation --edition system --check
./preview workstation --edition system --vm next-r2
~~~

Внутри ВМ команда `nixith system` показывает [настройки образа и установки](docs/results/workstation-7.4/system-r2/settings.png). Путь к конфигу выводит `nixith system source`. Пробное сравнение с копией запускается через `nixith system plan ФАЙЛ`.

Для входа сразу в IWC есть вариант `./preview workstation --edition system-iwc --vm iwc-r2`. У него три команды uutils и отключённый симулятор правил. Выберите новое имя ВМ для каждого образа. [Настройки установщика](docs/results/workstation-7.4/system-r2/system.png) · [Сравнение своей копии](docs/results/workstation-7.4/system-r2/diff.png).

В [System Tools](docs/results/workstation-7.4/system-tools.ru.md) доступны 64 команды uutils и сохранение проекта с настройками из установщика. Запустите `./preview workstation --edition system-tools --vm tools74`. В гостевой консоли выполните `nixith system save --installed mine` и `nixith system plan ~/mine/next.nith`. [Как выглядит результат](docs/results/workstation-7.4/system-tools/saved.png).

## Новый TUI-установщик

Попробуйте `make installer-tour` в терминале от обычного пользователя. Демо проходит все шаги на двух вымышленных дисках. В полях паролей и на итоговом экране нажимайте Enter. Для выхода с первого экрана выберите «Выйти из демо».

[Настройки и проверка установщика](docs/installer-tui.ru.md) · [Первый экран](docs/results/workstation-7.4/tui/welcome.png) · [План установки](docs/results/workstation-7.4/tui/plan.png). Команда `make installer-guide` создаёт автономную галерею из десяти снимков QEMU.

Для установки предыдущей версии в ВМ распакуйте комплект `NixithOS-Next-TUI-7.4-x86_64` и выполните в нём `python3 -I run.pyz --vm aurora --desktop`. Выберите свободное имя ВМ. При необходимости добавьте `--network`. В ранее собранных образах для `./preview` сохранён прежний диалог.

## Рабочая станция для x86-64 UEFI

[Посмотреть установку, вход и рабочий стол на четырёх снимках из QEMU](docs/workstation-tour.ru.md). [Собрать и запустить отдельный ISO со своим профилем Nith](docs/workstation-profile.ru.md).

В [Workstation](docs/workstation.ru.md) после входа доступны проводная сеть, IWC, файловый менеджер, Foot и Nano. Текстовый установщик создаёт раздел LUKS2 для данных и отдельный открытый раздел EFI. Подготовьте разные пароли для входа и разблокировки диска. Запустите `./preview workstation --vm studio --desktop --network` в каталоге проекта с собранным ISO. Флаг `--desktop` открывает рабочий стол после входа, `--network` подключает сетевой адаптер установленной ВМ. Оба флага можно опустить.

### KernShuffle

[Вариант Workstation с KernShuffle](docs/kernshuffle.ru.md) использует Linux 7.4.0 и uutils. На подготовленной машине выполните `./shuffle --vm shuffle --desktop --network`. Во время работы ВМ сборщик готовит другое расположение кода и данных ядра для следующего запуска. Проверьте `kernshuffle status` в госте и завершите сеанс через F12 и `off`. Для загрузки исходного ядра того же ISO выполните `./shuffle --baseline --vm shuffle --desktop`. В переносимом архиве один готовый вариант.

### Правила доступа и doas-rs

В [Access Lab r9](docs/access-console.ru.md#как-проверить-одну-команду-в-двух-проектах) можно заранее проверить, как изменение `system.access` повлияет на отдельную команду. Для примера выполните

~~~sh
./access-lab --audit-compare configs/console/next-personal.nith configs/console/next-r19.nith -- /bin/id -u
~~~

В отчёте видны оба поставщика и причины решений. Код 0 означает совпадение, код 1 означает изменение, а код 2 сообщает об ошибке. Для сверки двух таблиц с Rust и Rattle выполните `./access-lab --audit-diff old.nith new.nith`. Выполните `./access-lab --review configs/console/next-personal.nith -- /bin/id -u` или `./access-lab --compare old.nith new.nith`. Для [сверки Rust и Rattle](docs/access-console.ru.md#как-сверить-решения-rust-и-rattle) выполните `./access-lab --audit configs/console/next-personal.nith`. В [меню doas-rs](docs/access-console.ru.md#что-означает-544544) служба сверяет 544 сочетания признаков при старте и проверяет каждое решение с помощью Rattle. Симулятор разбирает правила для одного логина в отдельной ВМ без PAM. Команда из запроса не запускается.

В отдельном меню можно попробовать одно действие с учебным кодом. Чтобы выбрать меню в Nith, сохраните `./access-lab --example > my.nith`, укажите в файле `provider = doas-rs` или `provider = sudo-rs` и выполните `./access-lab --project my.nith`. До загрузки `./access-lab --plan` покажет граф ninit и правила, а `./access-lab --source` выведет исходный Nith. Запустите `./access-lab` или `./access-lab --provider sudo-rs`. Клавиша `I` показывает правило Nith, `1` запускает диагностику, `6` в режиме doas-rs перезапускает проверяющую службу и показывает её новый PID. Клавиша `Q` выключает ВМ. [Замеры всего запроса](docs/access.ru.md#замеры-одного-действия) доступны через `make bench-access-action`.

[Workstation Access](docs/access.ru.md) позволяет проверить правила `system.access` из Nith в консоли. `make access-demo` объясняет все три запроса на машине сборки. В установленной ВМ Access r5 можно [создать пример для своего логина](docs/access.ru.md#проект-для-своего-логина) и проверить его через `doas-rs preview-self`. Под логином `demo` попробуйте `doas-rs list-self` и `doas-rs explain-self -- /bin/id -u`. Команда [`doas-rs diff-self next.plan`](docs/access.ru.md#сравнение-своего-проекта) показывает изменения в вашем проекте. Симулятор работает без повышения прав, не читает пароль и не исполняет команду. Команда `make check-doas-pam` проверяет решение с PAM в отдельной ВМ. Для sudo-rs есть отдельные проверки. `make check-access-pam` использует `pam_unix`, а [`make check-console-session`](docs/access.ru.md#сеанс-sudo-rs-с-паролем-консоли) проверяет одну диагностическую команду с паролем консольного входа. Обе проверки запускаются в одноразовых ВМ. [Замеры проверки пароля](docs/access.ru.md#замеры-проверки-пароля) можно повторить через `make bench-access-pam`.

В отдельной ВМ `make check-doas-action` проверяет одну диагностическую службу через PID 1. [`make check-doas-service`](docs/access.ru.md#проверяющая-служба-под-управлением-ninit) проверяет последовательные запросы и перезапуски проверяющего процесса с сохранением очереди. [`make check-doas-reboot`](docs/access.ru.md#перезагрузка-после-аварийной-остановки) проверяет 12 аварийных остановок с диском ext4 в памяти. [`make check-doas-luks`](docs/access.ru.md#восстановление-на-luks2) проверяет те же прерывания на LUKS2.

[Запуск комплекта Access r5](docs/results/workstation-7.4/access-r5.ru.md) · [Проверка проекта в консоли](docs/results/workstation-7.4/access-r5/policy.png) · [59 команд uutils](docs/uutils-checks.ru.md) · [Проверка Rattle](access/rattle/README.ru.md).

### Команды uutils на Rust

[Сравнение `ls` в System r5](docs/uutils-checks.ru.md#скорость-ls-в-system-r5) охватывает каталоги от 8 до 8 192 файлов. В этом тесте у BusyBox меньше пиковая память и быстрее запуск на малых каталогах. На 1 024 файлах и выше меньшая медиана времени у uutils. Выбор сохраняется в `system.setup.utilities`.

Для отдельного образа с [49 командами uutils 0.13.0](docs/uutils-checks.ru.md) выполните `make workstation-uutils`, затем `make check-workstation-uutils`. Запуск из проекта — `./preview workstation --kit build/workstation-uutils-7.4 --vm rust-tools --desktop`. В обычной консоли и Foot проверьте `cat --version`, `cat /etc/nixith/coreutils` и `uutils --list`. Для сборки нужен многофункциональный исполняемый файл uutils из Nixpkgs с контрольной суммой из `tools/workstation_uutils.py`. Путь задаётся через `UUTILS_COREUTILS`. Каталог с командами добавляется в начало PATH после входа. Установщик, ранняя загрузка, службы и режим `safe` сохраняют исходный PATH с BusyBox.

Для выбора команд в [Nith](configs/console/uutils.nith) есть `make uutils-plan` и [`make check-uutils-profile`](docs/uutils-checks.ru.md#выбор-команд-через-nith). Выберите свой файл через `UUTILS_PROFILE=tools.nith`.

В отдельной ВМ `make check-uutils-files` проверяет [59 команд](docs/uutils-checks.ru.md#разбиение-файлов-и-контрольные-суммы), разбиение и сборку файлов, проверку сумм и оба варианта аварийного входа.

### Сборка из локальных исходников

[Source Builder r1](docs/source-builder.ru.md) позволяет собрать пример без Nix на хосте. С готовым архивом выполните `./source-builder build --example array ./my-array`, затем `./source-builder check --example array --results ./my-array`. Все 14 комплектов для x86-64 и ARM64 встроены в один файл.

[Source Kit](docs/source-kit.ru.md) готовит входы из Nixpkgs для переноса. [Сборка из ZIP](docs/source-kit.ru.md#сборка-из-полученного-комплекта) запускается через `./source-kit build KIT НОВЫЙ_КАТАЛОГ`. Каждый недостающий результат проверяется в двух чистых ВМ с Linux 7.4.0. Для проверки готовых файлов служит `./source-kit check KIT --results КАТАЛОГ`. Выполните `make source-kit-tools`, затем `./source-kit prepare configs/source/xxd-render.nith build/hex.zip` и `./source-kit plan build/hex.zip`. Для обмена с гостевой консолью используйте `./source-kit export build/hex.zip build/hex.nxsrc`.

[Source Lab r8](docs/source-console.ru.md#подготовить-все-варианты-для-одной-архитектуры) готовит четыре проекта одной командой. Создайте `mkdir -m 700 cache`, посмотрите план через `./source-lab --fill-cache cache --plan` и выполните `./source-lab --fill-cache cache`. После прерывания повторите последнюю команду. Все завершённые проекты будут проверены и использованы повторно. В [девяти проверках](docs/results/source-7.4/r8/fill-cache.tsv) повтор на полном кэше прошёл без QEMU.

[Source Lab r7](docs/source-console.ru.md#сборка-без-входа-в-систему) собирает и проверяет выбранный пример без активации профиля. Запустите `./source-lab --try my.nith --build-only --save-results my-results` с новым каталогом результата. Для готового `.nxsrc` с полным кэшем [повтор проходит без QEMU](docs/results/source-7.4/r7/README.ru.md).

[Source Lab r6](docs/source-console.ru.md#выбрать-сборку-в-терминале) позволяет выбрать сборку в [терминальном меню](docs/results/source-7.4/r6/menu.ru.txt) на русском и английском. Команда `./source-lab --choose my.nith` показывает варианты, параметры и зависимости. Если передать `--cache DIR`, меню укажет, что уже есть и сколько сборочных ВМ потребуется. При подтверждении сохраняется только файл Nith. Проверьте проект через `./source-lab --try my.nith --plan`.

[Source Lab r5](docs/source-console.ru.md#общий-кэш-сборок) умеет находить проверенные результаты прошлых сборок. Создайте пустой каталог `mkdir -m 700 my-cache`. После выбора варианта в `my.nith` выполните `./source-lab --try my.nith --cache my-cache --plan`. Уберите `--plan`, чтобы собрать недостающее и запустить программу в одноразовой ВМ. Команда `./source-lab --check --cache my-cache` проверит сохранённые результаты без QEMU. Одинаковые зависимости из разных проектов используются совместно в пределах одной архитектуры.

[Source Lab r4](docs/source-console.ru.md#собрать-и-попробовать) объединяет сборщик и консоль. Сохраните `./source-lab --print-options on > my.nith`, посмотрите `./source-lab --try my.nith --plan` и выполните `./source-lab --try my.nith`. Команды `show` и `nixith rollback` показывают результат и откатывают его вместе со службами. Команда с `--reuse-from КАТАЛОГ` проверяет и повторно использует готовые зависимости.

Консоль также принимает результат сборки через `./source-lab --results ./my-array`. В госте выполните `nixith apply --project received --require-build-lock on.lock` и `show`. До явного применения профиль остаётся пустым.

Встроенные примеры тоже доступны на Linux 7.4.0. Из каталога проекта запустите `./source-lab`. В госте выполните `nixith apply --options off.nith`, затем `show`. Посмотрите выбранные зависимости через `nixith build-lock`. Сравните с `nixith apply --options on.nith --require-build-lock on.lock` и вернитесь через `nixith rollback`. Для второго примера запустите `./source-lab --example component`. Оба примера работают на x86-64 и ARM64.

`make source-plan-demo` показывает проверенные входы для [xxd-include из Nixpkgs](docs/source-lab.ru.md). `make check-source-build` сравнивает результаты двух независимых сборок в Linux 7.4.0. Для сохранения проверенного NAR есть `make source-package`. Затем `make check-source-profile` проверит применение, прерывание и совместный откат пакета и службы в ВМ. Для ARM64 есть `make arm64-source-package` и `make check-arm64-source-profile`. Смешанный профиль с `hello` из кэша и `xxd-include` из исходников проверяется через `make check-mixed-profile` и `make check-arm64-mixed-profile`. На x86-64 `make check-mixed-reboot` проверяет холодный запуск, а `make check-mixed-power-cut` прерывает ВМ в четырёх точках `apply` и проверяет восстановление. Опыт не меняет установленный профиль.

Для [фиксации выбора](docs/source-lab.ru.md#как-закрепить-сборку) используйте `make source-variant-plan SOURCE_SAVE_BUILD_LOCK=build/renderer.lock`. Перед сборкой можно потребовать совпадения через `SOURCE_REQUIRE_BUILD_LOCK=build/renderer.lock`.

Для двух профилей с параметрами сборки в одноразовой ВМ есть [сохранение выбранного варианта](docs/source-lab.ru.md#сохранение-выбора-в-проекте). `nixith save-source ИМЯ` сохраняет действующий вариант, `nixith plan --project ИМЯ` заново проверяет его файлы, `nixith apply --project ИМЯ` применяет выбор без перезаписи черновика. [Перенос между сеансами](docs/source-lab.ru.md#перенос-между-сеансами) работает через `nixith export-source ИМЯ` и `nixith import-source ИМЯ ФАЙЛ`. Для активации нужен отдельный `apply`.

[Следующие этапы для Rust и Rattle](docs/rust-roadmap.ru.md) охватывают сборку из исходников, выбор системных утилит и управление привилегиями.

### Резервная копия Workstation

После `off` скопируйте выключенную ВМ командой `./preview workstation --vm studio --backup "$HOME/studio-1.nx"`. Восстановите её под новым именем через `./preview workstation --vm recovered --restore-from "$HOME/studio-1.nx"`. Проверьте `./preview workstation --vm recovered --check` и войдите в копию с прежними паролями. Потребуется та же сборка ISO, для своего образа укажите тот же `--kit`. Обе команды работают без QEMU. Переносимый запуск поддерживает тот же формат. [Как перенести свою копию](docs/results/workstation-7.4/portable.ru.md#резервная-копия-и-перенос).

### Переносимый комплект Workstation

Чтобы показать систему без установки, выполните `make workstation-tour`. Получится один файл `build/NixithOS-Next-Workstation-7.4.ru.html` с пятью снимками из QEMU, пояснениями и примером профиля. Его можно открыть в браузере без интернета.

Команда `make workstation-portable` собирает из проверенного `build/workstation-7.4` отдельный каталог `build/NixithOS-Next-Workstation-7.4-x86_64`. Команда `make check-workstation-portable` проверяет файлы, устанавливает систему в тестовой ВМ и открывает её после перемещения комплекта. Команда `make workstation-archive` упаковывает проверенный каталог в новый файл `.tar.gz` рядом с ним. Другой путь можно задать переменной `WORKSTATION_PORTABLE` во всех трёх командах.

Получателю нужны Linux, Python 3.11+ и `qemu-system-x86_64` с GTK. В распакованном каталоге сначала выполните `sha256sum -c SHA256SUMS`, затем `python3 -I run.pyz --check`. Для запуска используйте `python3 -I run.pyz --vm studio --desktop`. Добавьте `--network` для Ethernet. [Инструкция для получателя](docs/results/workstation-7.4/portable.ru.md) входит в архив под именем `README.ru.md`. Переносимый запуск хранит ВМ в пользовательском каталоге состояния отдельно от `./preview`.

## Консольный установщик для x86-64 UEFI

[Четыре экрана из работающей ВМ](docs/console-tour.ru.md) показывают диагностику, установку, запуск службы и откат.

Запустите `./preview installer --tty --vm desk` от обычного пользователя. Установка и вход проходят в этом же терминале без графического сеанса. Укажите `vda`, дважды введите временный пароль от 10 символов латиницей и подтвердите `install vda`. Система загрузится без флешки. Войдите с тем же паролем.

Введите `off` и дождитесь сообщения о сохранении. Повторите команду запуска для входа в ту же установку. Сжатый диск в `build/tty-vms/desk/disk.nx` содержит личные файлы без шифрования. Без `--vm desk` диск существует до выключения.

После `off` можно [скопировать конфиг на хост](docs/console-install.ru.md#скопировать-конфиг-на-хост) командой `./preview installer --tty --vm desk --save-config ~/desk.nith`. В новый файл попадёт только `/home/demo/profile.nith` с последними правками.

Если в проекте остался диск первой локальной альфы, используйте [обновление в отдельную копию](docs/console-install.ru.md#обновить-копию-вм). Исходная ВМ сохраняется.

Для установки с собственным списком программ и служб сначала выполните `make plan-installer-profile FIRST_PROFILE=configs/user/report.nith`. [Как собрать свой образ и выбрать профиль при первом входе](docs/console-install.ru.md#собственный-профиль-при-установке).

Для отдельного окна QEMU есть `./preview installer` и `./preview installer --vm desk`. Оконная версия хранит свои диски отдельно в `build/console-vms`.

[Загрузочный ISO](docs/console-iso.ru.md) для виртуального CD/DVD находится в `build/console-iso-7.4/NixithOS-Next-7.4-x86_64.iso`. Размер 128 МиБ, SHA-256 `e5a85e237c0090459068803d781f58f4f0adc6bc983d5ed6b2bb22d6589f789e`. В проекте запустите `./preview installer --iso --vm lab-cd`. В другой ВМ достаточно подключить ISO и новый виртуальный диск. После установки извлеките ISO. [Подробности и проверки](docs/console-install.ru.md#установка-с-iso).

[Инструкция к установщику](docs/console-install.ru.md) описывает проверку пакетов и служб после перезагрузки, откат, восстановление и переносимый файл `build/nixith-installer-7.4.pyz`. Для [проверки без установки и без диска](docs/diagnostic-iso.ru.md) есть `./preview diagnostic --iso` и отдельный `build/diagnostic-iso-7.4/NixithOS-Next-Diagnostic-7.4-x86_64.iso`.

Остальные учебные профили с флагом `nixith.test=1` открывают консоль без пароля. В `user` это `demo` с UID 1000, в системных примерах — root.

### Комплект установщика для друга

Для передачи целиком подготовлена одна папка `build/NixithOS-Next-7.4-console-alpha`. В ней два ISO, терминальная программа, инструкции и снимки экранов. Начните с `README.ru.md`. Перед передачей выполните `make check-console-release`. [Как сверить файлы](docs/console-install.ru.md#комплект-для-проверки-другим-человеком). Не передавайте весь `build`.

В `build/console-alpha-7.4` лежат терминальный установщик, [краткая инструкция](docs/console-alpha.ru.md), `BUILD.json` и `SHA256SUMS`. Перед передачей проверьте `make check-console-kit`. Проверка отклонит лишние файлы, в том числе каталоги с личными дисками. Для первого запуска скопируйте только `nixith-installer-tty-7.4.pyz` в свою рабочую папку.

## Попробовать систему вместе с другом

Для первого знакомства подойдёт [пятиминутный пример](docs/start.ru.md). В `build/nixith-7.4.pyz` есть Linux 7.4.0, консоль `demo` и семь программ для x86-64 и ARM64. После сверки SHA-256 выполните `python3 -I nixith-7.4.pyz` из каталога с файлом. Чтобы сразу применить проверенный конфиг, добавьте `--boot-profile report.nith`. Обычный `--config report.nith` оставляет применение за вами.

### Системная консоль в отдельной ВМ

На этой машине выполните `~/Projects/nixith-next/preview lab`. В консоли `nixith>` введите `nixith add hello`, `nixith plan`, `nixith apply` и `hello`. Выход — `off`. Для ARM64 запустите `~/Projects/nixith-next/preview lab --system aarch64-linux`.

Файл `build/nixith-lab-7.4.pyz` содержит обе архитектуры, редактируемый пример, пять программ и список имён Nixpkgs. [Инструкция для друга и SHA-256](docs/lab.ru.md).

Для загрузки через прошивку OVMF и GRUB выполните `~/Projects/nixith-next/preview uefi`. Этот вариант запускает тот же учебный пример на x86-64 с виртуального диска только для чтения. [Проверка загрузки UEFI](docs/uefi.ru.md).

## Терминал с редактором

Из корня проекта запустите `./preview user --archive build/nixith-terminal-7.4.pyz --boot-profile configs/user/terminal.nith`. В госте откройте `micro notes.txt`. Нажмите Ctrl+S для сохранения и Ctrl+Q для выхода из редактора. [Профиль с десятью программами и перенос заметки на ARM64](docs/terminal.ru.md) также показывает, как увидеть дерево процессов и сохранить домашний каталог перед выключением.

## Попробовать без прав root в госте

Можно запустить [свой конфиг при входе](docs/profile.ru.md#применить-профиль-при-входе). Из каталога проекта выполните `./preview user --boot-profile configs/user/report.nith`. К первому приглашению `nixith>` уже доступны `jq` и результат `cat report.log`. Вернуться к исходному набору можно через `nixith rollback`. Для проверки файла перед запуском служб используйте `--packages --config`.

`~/Projects/nixith-next/preview user --uefi` запускает [личный профиль с виртуального диска](docs/uefi.ru.md#личный-профиль) через OVMF и GRUB. Эта консоль x86-64 работает от `demo` с UID 1000. В госте можно выполнить `nixith apply demo`, `cat report.log`, `nixith rollback` и `off`.

Выполните `~/Projects/nixith-next/preview user`. Пользователь `demo` управляет своими службами через `svc`. Команды `svc plan demo` и `svc apply demo` добавят службу `greeting`. Посмотрите результат через `cat greeting.log`, выполните `svc rollback` и завершите ВМ командой `off`. Для ARM64 добавьте `--system aarch64-linux`. Для друга готов отдельный файл `build/nixith-user-7.4.pyz` с обеими архитектурами. [Как изменить свои службы через Nith и проверить файл](docs/user.ru.md).

### Свои программы и службы в одном файле

Запустите `~/Projects/nixith-next/preview user --packages`. В госте введите `nixith plan demo`, `nixith apply demo`, `cat report.log`. Служба от имени `demo` запустит `jq` из Nixpkgs и запишет `42`. Команда `nixith rollback` откатит программы и службы вместе. Ваш конфиг — `/home/demo/profile.nith`. [Редактирование и перенос между x86-64 и ARM64](docs/profile.ru.md).

Для своего файла выполните `~/Projects/nixith-next/preview user --packages --config ~/Projects/nixith-next/configs/user/report.nith`. В госте просмотрите копию командой `cat profile.nith`, затем выполните `nixith plan` и `nixith apply`. Для друга подготовлен [единый файл с обеими архитектурами](docs/profile.ru.md#один-файл-для-друга) `build/nixith-profile-7.4-r2.pyz`. Он поддерживает `--config` и сохранение через `--home`.

После `home save` и `off` забрать свой [изменённый конфиг](docs/profile.ru.md#забрать-изменённый-конфиг-из-вм) на хост можно без запуска ВМ через `~/Projects/nixith-next/preview user --home ~/my-demo-home --save-config ~/my-profile.nith`. Укажите свободное имя файла.

Чтобы [войти с профилем из сохранения](docs/profile.ru.md#войти-с-проверенным-профилем), проверьте скопированный файл и выполните `./preview user --home ~/my-demo-home --restore 1 --resume-profile ~/my-profile.nith`. Подставьте номер проверенной версии. Если файлы различаются, ВМ не запустится.

В свежих локальных профилях `./preview system` и `./preview user --packages` команда `nixith ps` показывает службы с PID. [Включение и отключение автозапуска](docs/profile.ru.md#процессы-и-автозапуск) меняет черновик до `nixith apply`.

Команда `nixith why verify-package` в [системной ВМ](docs/system.ru.md#почему-служба-запускается) показывает цепочку от `boot`. В [личной ВМ](docs/profile.ru.md#откуда-берётся-служба) с `--packages --config configs/user/report.nith` попробуйте `nixith why worker` и `nixith why --draft report`.

### Свои пакеты из Nixpkgs

Команда `./nixith-vm requests --config configs/user/tools.nith --no-nix --total` покажет [общий размер пакетов](docs/catalog.ru.md#общий-размер-набора) и оценку того, сколько байтов ещё нужно загрузить для каждой архитектуры.

До загрузки ВМ из корня проекта выполните `./nixith-vm requests --archive build/nixith-7.4.pyz --config configs/user/report.nith`. [План для конкретного архива](docs/profile-packages.ru.md#проверить-конфиг-до-загрузки) покажет программы и порядок изменения служб на обеих архитектурах. При нехватке программ вы увидите их имена.

Чтобы проверить команды служб после правки в госте, запустите `./preview user --archive build/nixith-checked-7.4.pyz --config configs/user/report.nith`. В этой [сборке для x86-64 и ARM64](docs/profile-packages.ru.md#проверить-команды-служб-внутри-вм) `nixith plan` обнаружит отсутствующий исполняемый файл ещё до применения.

Чтобы выбрать программу прямо в ВМ, выполните `~/Projects/nixith-next/preview user --nixpkgs --home ~/my-demo-home`. В госте попробуйте `nit discover --limit 5 file`, `nixith request file which`, `nixith requests`, `home save` и `off`. На хосте команда `~/Projects/nixith-next/nixith-vm requests --home ~/my-demo-home --no-nix --cache` покажет версии для двух архитектур. [Как собрать следующий образ из сохранения и включить программы](docs/profile-packages.ru.md#запросить-новую-программу-из-гостя).

Из корня проекта запустите `./preview user --archive build/nixith-profile-tools-7.4.pyz --config configs/user/tools.nith`. В госте введите `nixith plan`, `nixith apply` и `cat report.log`. Служба покажет архитектуру двоичного файла `rg`. Свой архив можно собрать командой `./nixith-vm profile ~/my-tools.pyz --packages file which --no-nix`. [Выбор программ по конфигу, перенос на ARM64 и готовые архивы](docs/profile-packages.ru.md).

### Продолжить работу после выключения

Запустите `~/Projects/nixith-next/preview user --home ~/my-demo-home` с новым путём. Внутри ВМ введите `echo hello >note`, `home save` и `off`. При следующем запуске с тем же путём прочитайте `cat note`. Можно перейти с x86-64 на ARM64 через `--system aarch64-linux`. [Как посмотреть версии, отменить сохранение и вернуться к старому черновику](docs/home.ru.md). У [переносимого архива с этой функцией](docs/home.ru.md#один-файл-для-друга) имя `build/nixith-home-7.4.pyz`.

## Показать систему с одного файла

На этой машине с готовой сборкой выполните из Fish или Bash

```sh
~/Projects/nixith-next/preview demo
```

На стенде от запуска `preview demo` до консоли прошло 0,82 с по медиане шести запусков. [Как измеряли](docs/startup.ru.md#от-команды-до-приглашения-оболочки).

Для запуска в другом Linux достаточно одного файла `build/nixith-system-7.4.pyz`, Python 3.11+ и QEMU. Откройте каталог с файлом и выполните `python3 -I nixith-system-7.4.pyz`. [Проверка суммы, краткая инструкция и сборка](docs/demo.ru.md).

### Один файл для x86-64 и ARM64

Для запуска одной и той же службы на обеих архитектурах есть `build/nixith-universal-7.4.pyz`. На этом компьютере выполните `~/Projects/nixith-next/preview universal`. В госте проверьте `uname -mr`, `cat /run/report.log` и `nit verify`. После `off` выберите ARM64 через `~/Projects/nixith-next/preview universal --system aarch64-linux`. [Инструкция для друга и сборка собственного архива](docs/universal.ru.md).

## Один конфиг для пакетов и служб

Чтобы собрать тот же пример с текущими правками, на этом компьютере выполните от обычного пользователя

```sh
~/Projects/nixith-next/preview system
```

В [system.nith](configs/console/system.nith) описаны параметры ВМ, пакеты и весь граф служб. [report.nith](configs/console/report.nith) добавляет пакет `jq` и службу `report`. В приглашении `nixith>` проверьте смену конфигурации

```sh
nixith source
nixith plan demo
nixith apply demo
cat /run/report.log
nixith status
nixith rollback
off
```

В журнале появится `42`. Служба использует программу из выбранного пакета. Для собственных изменений служат `nixith edit`, `nixith plan` и `nixith apply`. Эта ВМ хранит изменения в оперативной памяти. [Как сохранять и восстанавливать конфигурации](docs/system.ru.md).

### Добавить программу без vi

Запустите `~/Projects/nixith-next/preview system`. В госте попробуйте

~~~sh
nit available
nixith add hello
nixith plan
nixith apply
hello
nixith remove hello
nixith apply
nixith rollback
~~~

`add` меняет список в `system.nith`. `remove` переносит выбранную программу в `optional`. Обе команды проверяют конфигурацию до записи. Список запущенной системы меняет `apply`. Последний откат вернёт `hello` в активное поколение, а черновик останется в редакторе. [Как это устроено](docs/system.ru.md#выбрать-программы-без-vi).

### Сохранить правку из ВМ

При запуске разрешите разовый экспорт в **новый** каталог на хосте

```sh
~/Projects/nixith-next/preview system --export ~/my-report
```

В госте выполните `nixith apply demo`, `nixith export demo` и `off`. После сообщения `Saved` запустите сохранённую версию через `~/Projects/nixith-next/preview system --config ~/my-report/system.nith`. Для своего файла используйте `nixith apply` и `nixith export` без слова `demo`. [Как устроен экспорт](docs/system.ru.md#сохранить-результат-на-хосте).

Для ARM64 используйте `~/Projects/nixith-next/preview arm64 --export ~/arm-report`. Команды в госте те же. [Пример повторного запуска](docs/arm64.ru.md#сохранить-изменения-из-гостя).

### Найти программу

С рабочей машины выполните `~/Projects/nixith-next/nixith-vm search --nixpkgs vim --limit 5`. Для поиска из самой ВМ запустите `~/Projects/nixith-next/preview system --nixpkgs` или `~/Projects/nixith-next/preview arm64 --nixpkgs`. В приглашении `nixith>` введите `nit discover --limit 5 vim`. Среди 28 835 имён есть и группы пакетов. Точный список программ, включённых в эту ВМ для установки, показывает `nit available`. Команда `~/Projects/nixith-next/nixith-vm resolve vim` покажет версию и путь для обеих платформ без создания проекта. Флаг `--cache` проверит все локальные зависимости. [Как пройти от поиска до проверки на двух архитектурах](docs/catalog.ru.md#поиск-по-именам-nixpkgs).

### Свой конфиг вне репозитория

Для нового проекта выполните команды на хосте. Имя каталога можно изменить. Команда `init` работает один раз и откажется перезаписывать существующий каталог.

```sh
cd ~/Projects/nixith-next
./nixith-vm init ~/my-nixith
./preview system --config ~/my-nixith/system.nith --check
./preview system --config ~/my-nixith/system.nith
```

Редактируйте `~/my-nixith/system.nith` на хосте, чтобы сохранить правки между запусками. В госте `nixith source` покажет путь к отдельной копии. Для неё доступны `nixith edit`, `nixith plan`, `nixith apply` и `nixith rollback`. Хостовая команда `./nixith-vm apply ~/my-nixith/system.nith` проверит загрузку и сохранит образ для `./nixith-vm run`. [Что именно попадает в ВМ](docs/system.ru.md#личный-проект).

### Запустить свой проект на другой архитектуре

Из каталога `~/Projects/nixith-next` можно перенести [пример ARM64](configs/arm64/report.nith) на x86-64

~~~sh
./nixith-vm retarget configs/arm64/report.nith ~/my-x86 --system x86_64-linux --no-nix
./preview system --config ~/my-x86/system.nith
~~~

В этой ВМ `uname -m` покажет `x86_64`, а `cat /run/report.log` выведет `Hello, world!`. [Перенос на ARM64](docs/catalog.ru.md#сменить-архитектуру) работает так же. Команда сохраняет оригинал и подбирает версии и пути пакетов для новой платформы.

### Добавить пакеты из Nixpkgs

Команда `./nixith-vm search` покажет программы из проверенных локальных каталогов. Для ARM64 добавьте `--system aarch64-linux`. Если все имена известны, `./nixith-vm init ~/my-tools --no-nix --packages file which` создаст проект без запуска Nix. [Поиск и локальная сборка списка](docs/catalog.ru.md#без-вычисления-nixpkgs).

Для нового проекта можно сразу выбрать программы командой `./nixith-vm init ~/nixith-tools --packages file which`. В существующем личном проекте отредактируйте список в `system.nith`, например `[ripgrep, file, which]`. Из корня репозитория выполните

```sh
./nixith-vm lock ~/nixith-tools/system.nith
./nixith-vm packages ~/nixith-tools/system.nith
./nixith-vm fetch ~/nixith-tools/system.nith
./preview system --config ~/nixith-tools/system.nith
```

Для новых имён нужны уже закреплённые исходники Nixpkgs на хосте. Для получения недостающих пакетов из сети предусмотрены `fetch` и `profile --fetch`. В ВМ выполните `which file` и `file -Lb /profile/bin/rg`. [Как это работает и как запустить свою службу](docs/catalog.ru.md).

Если программа понадобится позже, добавьте её в `optional`. Например, `./nixith-vm init ~/my-lab --optional file which` подготовит каталог для запуска с одной программой `ripgrep`. [Как включить и убрать дополнительные пакеты без перезагрузки](docs/catalog.ru.md#добавить-программы-после-загрузки).

## Попробовать на рабочей машине

На рабочей машине запуск из Fish или Bash занимает одну команду. Запускайте от обычного пользователя.

```sh
~/Projects/nixith-next/preview
```

[Сценарий](preview) выбирает профиль `apps` и проверяет контрольные суммы перед запуском. Выбранный на стенде набор можно увидеть через `readlink build/active`. Предыдущий набор доступен через `NIXITH_SET=build/locked ./preview` из корня проекта. Без ссылки используется `build/preview`. Переменная `NIXITH_SET` позволяет выбрать другой набор для конкретного запуска. Параметр `dinit` выбирает второй менеджер служб. Для этой команды нужен QEMU в PATH, переменная `QEMU` или подготовленная локальная ссылка `build/bin/qemu-system-x86_64`.

В госте приглашение выглядит как `nixith>`. Введите по очереди

```sh
commands
uname -r
cat /proc/1/comm
svc list
svc status boot
nit list
nit search grep
nit show hello
nit systems
nit show --system aarch64-linux hello
hello
rg '^ID=' /etc/os-release
nith check /etc/nixith/source/system.nith
off
```

Команда `commands` показывает путь к конфигурации, доступные в этом режиме действия и список исполняемых программ из `/profile/bin`. Список обновляется после установки и отката. Все встроенные команды оболочки можно посмотреть через `help`, утилиты BusyBox — через `busybox --list`. Команда `off` выключает гостя. По умолчанию он запускается без сети и дисков. Для теста DHCP используйте `./preview --network`, затем в госте выполните `svc start network`, `ip -4 addr show eth0` и `off`. Включён ограниченный сетевой режим QEMU.

Команда `nit systems` выводит платформы и число записей в подписанном каталоге. В этой версии в нём по шесть пакетов для `aarch64-linux` и `x86_64-linux`. Выбор через `--system` относится к одному запросу `search` или `show`. Например, `nit search --system aarch64-linux grep` найдёт ripgrep для ARM64. В обычном профиле `nit list` и работающие программы относятся к x86-64.

### Запустить программу для ARM64

Для этого есть отдельная [ВМ cross](docs/cross.ru.md). С хоста выполните `~/Projects/nixith-next/preview cross`. В госте можно запустить службу из [cross.nith](configs/console/cross.nith) и проверить её вывод

```sh
svc start arm64-hello
cat /run/arm64-hello.log
arm64 list
arm64 file hello
arm64 rg '^ID=' /etc/os-release
off
```

Служба подготовит отдельный профиль в памяти и запишет `Hello, world!`. Для запуска у друга есть [отдельный файл `nixith-cross-7.4.pyz`](docs/cross.ru.md#передать-один-файл). Ядро Linux 7.4.0 и ninit работают на x86-64. Внутри ВМ `qemu-aarch64` исполняет программы ARM64 из Nixpkgs.

### Полная система ARM64

Для загрузки ядра Linux 7.4.0, PID 1 `ninit`, `nith`, `nit` и `nixith` на AArch64 выполните `~/Projects/nixith-next/preview arm64`. На x86-64 QEMU эмулирует всю машину. Внутри ВМ `uname -m` покажет `aarch64`. Откройте [конфигурацию](configs/arm64/system.nith) или [короткую инструкцию](docs/arm64.ru.md). Для передачи есть [один файл с системой ARM64](docs/arm64.ru.md#передать-один-файл). Для разработки можно [подготовить инструменты через `nit`](docs/arm64-build.ru.md) из сохранённых пакетов Nixpkgs.

~~~sh
nixith plan demo
nixith apply demo
cat /run/report.log
nit verify
nixith rollback
off
~~~

### Где менять настройки

У обычного запуска `./preview` точка входа — [apps.nith](configs/console/apps.nith). Она импортирует [services.nith](configs/console/services.nith) и указывает [apps.lock](configs/console/apps.lock). В каталоге `etc` лежат тексты системных файлов. Сборка использует локальный кэш, а проверка метаданных выполняется без сети.

Из каталога проекта обычным пользователем можно выполнить

~~~sh
./preview --source
./preview --check
./preview --rebuild
~~~

Первая команда показывает путь к точке входа. Вторая проверяет экспорт системы, подпись индекса, выборку пакетов и доступность метаданных зависимостей без распаковки NAR. Третья заново проверяет архивы, собирает временное поколение, запускает его и удаляет временные файлы при штатном выходе. Неизменные объекты сохраняются в кэше. Запуск без параметров продолжает использовать прежнюю проверенную сборку.

Для обычного профиля с отдельными модулями скопируйте каталог `configs/console` с импортами и lock-файлами в новый каталог `~/my-apps`. В копии можно поменять `hostname` и проверить своё изменение, например

~~~sh
./preview --config ~/my-apps/apps.nith --check
./preview --config ~/my-apps/apps.nith
~~~

Затем выполните `hostname` в госте. Для именованного профиля dinit используйте `./preview dinit --check` и `./preview dinit --rebuild`. Параметр `--network` добавляет ограниченный адаптер. На этой машине ссылки на доверенные локальные инструменты лежат в `build/bin` и `build/inputs`. На другом компьютере понадобятся пути из раздела о сборке.

### Сохранить свою сборку ВМ

Команда [nixith-vm](nixith-vm) хранит поколения отдельно от `preview`. Все действия выполняются от обычного пользователя на хосте. ВМ запускается без сети и дисков. Из каталога проекта выполните

```sh
./nixith-vm source
./nixith-vm plan
./nixith-vm apply
./nixith-vm status
./nixith-vm run
```

Первая команда покажет полный путь к конфигурации. Первоначально это [apps.nith](configs/console/apps.nith). После редактирования `plan` собирает временный образ и показывает изменения пакетов, компонентов, файлов и служб. Для ninit команда также выводит ожидаемый порядок остановки и запуска служб. Команда `apply` проверяет загрузку и выключение отдельной ВМ. При успехе следующий `run` использует сохранённый результат. Повторный `apply` без изменений сохраняет номер. В госте введите `off`, чтобы вернуться в терминал хоста.

Для смены профиля и возврата к предыдущему поколению выполните

```sh
./nixith-vm plan configs/console/tools.nith
./nixith-vm apply configs/console/tools.nith
./nixith-vm generations
./nixith-vm diff
./nixith-vm rollback
```

Звёздочка показывает выбор для следующего запуска. Команда `diff` сравнивает предыдущий образ с выбранным. Можно указать два номера, например `./nixith-vm diff 1 2`. Для сравнения сохранённых поколений не требуются исходники, сборка или запуск ВМ. Команда `rollback 2` выбирает поколение с номером 2. Откат работает и с испорченным исходником. Сам текст на хосте останется таким, каким вы его сохранили. Уже запущенные ВМ продолжают работу. [Подробнее о хранении, проверках и ограничениях](docs/vm.ru.md).

### Передать другу свою сборку

Уже проверенное поколение можно упаковать без сборки и запуска ВМ

```sh
./nixith-vm generations
./nixith-vm pack ~/my-nixith.pyz
```

Для другого номера добавьте `--generation 1`. Перед отправкой проверьте, что в гостевых файлах `/etc` и аргументах служб нет секретов. Получателю понадобятся Linux, Python 3.11+ и QEMU. [Как сверить SHA-256 и запустить файл](docs/vm.ru.md#передать-своё-поколение-одним-файлом).

### Выбрать программы

В [tools.nith](configs/console/tools.nith) можно изменить список программ, оставив общий [catalog.lock](configs/console/catalog.lock) с закреплёнными версиями.

```nith
packages "catalog.lock" "x86_64-linux" [ripgrep, hello, fd, jq, tree]
```

Команда `./preview tools` открывает готовую сборку. Для своей версии выполните `./preview tools --check`, затем `./preview tools --rebuild`. Флаг `--source` показывает, какой файл редактировать. В госте проверьте результат через `nit list`, `fd --version`, `echo 21 | jq '. * 2'` и `tree /etc/nixith/source`.

В этом примере службе `verify-package` нужен `ripgrep`. Если убрать его из списка, компилятор укажет на зависимость. В экспортируемый `nit.lock` попадают только выбранные программы в каноническом порядке. Без списка Nith выбирает все записи указанного lock-файла.

### Установить программу в работающей ВМ

На этом компьютере выполните `~/Projects/nixith-next/preview --packages`. Внутри приглашения `nixith>` можно попробовать

```sh
nit available
nit install jq
echo 21 | jq '. * 2'
nit verify
nit remove jq
nit rollback
jq --version
nit generations
off
```

Программы устанавливаются в памяти из подписанных данных локального кэша. В этом режиме доступны `fd`, `hello`, `jq`, `ripgrep` и `tree`. Системные пакеты из исходного конфига защищены от удаления. Для сохранения выбора после выключения укажите программы в [tools.nith](configs/console/tools.nith) и примените конфигурацию через `./nixith-vm apply configs/console/tools.nith` на хосте. [Подробности проверки и сборки](docs/packages.ru.md).

### Зачем нужны nit, nith и BusyBox

- `nit` находит пакеты из подписанного каталога. `nit list` сверяет весь активный lock-файл с выборкой для своей платформы. `nit show hello` работает и в профиле без установленного hello. Команда `nit available` в отдельной ВМ `./preview --packages` показывает доступные для установки пакеты. Обычные образы поставляются без архивов NAR.
- `nith` проверяет описание системы и генерирует граф служб. В подготовленных примерах сборщик сохраняет проверяемую копию проекта в `/etc/nixith/source`. Итоговый список программ хранится в `nit.lock`. У профиля `tools` рядом лежит `catalog.lock` для редактирования выборки. Повторный экспорт должен дать те же данные. Произвольные каталоги с пользовательскими исходниками в образ не копируются.
- Статический BusyBox даёт временную оболочку и утилиты начальной загрузки. `busybox --list` показывает их список. В интерактивной оболочке для 25 частых команд настроены сокращения. `help` показывает встроенные команды оболочки. Загрузкой служб управляет выбранный PID 1.

### Применить изменения служб без перезагрузки

На хосте выполните `./preview --live`. Это отдельная временная ВМ. Внутри неё выполните по очереди

```sh
live source
live plan demo
live apply demo
svc status worker
live rollback
live status
off
```

В этой ВМ PID 1 — ninit с частным каталогом поколений в памяти. Сначала вы увидите план добавления процесса `worker`. После применения он появится в списке служб. Откат вернёт исходный граф и сохранит сеанс консоли. Для своего изменения используйте `live edit`, `live plan` и `live apply`. [Файлы, проверки и пример своей службы](docs/live.ru.md).

### Изменить граф и посмотреть последствия

В госте с ninit сделайте копию конфигурации и включите в ней сеть в список обязательных служб. Сравнение работает и без сетевого адаптера.

```sh
cp -r /etc/nixith/source /tmp/alternative
cd /tmp/alternative
sed -i 's/requires = \[console\]/requires = [console, network]/' services.nith
nith check system.nith
nith plan --socket /run/ninitctl system.nith
svc status network
```

Увидите `start network` в плане. Пока выполнялся только предварительный просмотр, состояние службы сохранится. В чистом госте это `stopped`. Для применения изменений во время работы используйте отдельную ВМ `./preview --live`. У обычного запуска смена графа через `nith apply` отключена.

### Попробовать с другом

Сначала покажите [конфигурацию ninit](configs/console/ninit.nith) и [граф служб](configs/console/services.nith). При включении системы ninit читает уже проверенный граф. Зависимость консоли выполняет поиск через `rg`, установленный из nixpkgs. Если команда завершилась успешно, появляется приглашение `nixith>`. Сеть можно запустить позже. В [варианте с приложением](configs/console/apps.nith) меняется только выбранный lock-файл. В результате появляется `hello`. Для этого не нужно менять скрипт запуска или собирать новое ядро.

| Профиль | Что проверяет |
| --- | --- |
| [ninit](configs/console/ninit.nith) | Системный ninit, запуск пакета, консоль и отдельная сеть |
| [dinit](configs/console/dinit.nith) | Тот же граф, сгенерированный для dinit |
| [apps](configs/console/apps.nith) | Добавление hello и сохранение остальных пяти объектов |
| [tools](configs/console/tools.nith) | Выбор пяти программ из шести закреплённых записей, проверка их команд |
| [cross](configs/console/cross.nith) | Отдельный профиль ARM64 с проверкой файлов и запуском службы по запросу |
| [iwc](configs/console/iwc.nith) | IWC и окно xdg-shell с UID 1000 |
| [dwr-rattle](configs/console/dwr-rattle.nith) | DWR, собранный на Rattle, и то же окно |

Графику проверяет клиент Wayland на виртуальном экране с pixman. Он рисует окно, дожидается ответа о кадре, затем проверка завершает сеанс и повторяет вход. Проверяются новый PID, права, удаление обоих сокетов и второй ответ. В профилях нет XWayland, аппаратной графики, интерактивного экрана входа и панели. В локальной сборке DWR используются инструкции AVX.

## Как устроена сборка

В рабочем каталоге лежат три соседних проекта.

| Путь в `~/Projects` | Роль |
| --- | --- |
| `ninit-next` | Rust-компилятор Nith, PID 1, клиент, экспорт для dinit, проверки Rattle. План в `docs/roadmap.ru.md` |
| `nit-next` | Пакетный менеджер на Rust. Подписанный индекс nixpkgs, проверка метаданных кэша, чтение NAR, профили, поколения и откат |
| `nixith-next` | Сборка образов, запуск в QEMU, проверка загрузки, обновления, ISO, эксперименты с ядром |

Сборщик записывает новое поколение в свободный каталог. После этого готовый образ можно загружать многократно.

```bash
python3 tools/image.py configs/console/ninit.nith build/my-first-generation
python3 tests/boot.py build/my-first-generation --offline
```

1. `nith system` проверяет типы, импорты и зависимости. Указание `pkg:ripgrep/rg` разрешается через путь из lock-файла.
2. `nit install` сверяет подпись индекса и lock, проверяет подписи narinfo и хеши распакованных NAR. Все пути попадают в отдельный временный корень.
3. [Сборщик](tools/image.py) записывает ядро и пять последовательных архивов newc. Их порядок задают `packages`, `boot`, `services`, `etc`, `desktop`. Слой `boot` включает клиент `nit`. Слой `desktop` включает также консоль и её справку. В `generation.json` находятся SHA-256 всех объектов, готового initramfs и lock-файла. Повторная сборка проверяет существующие объекты и переиспользует файлы кэша. Создание временного дерева и проверка входных архивов пока выполняются заново.
4. При загрузке [начало /init](boot/init) подключает виртуальные файловые системы. Сборщик добавляет [обычный запуск](boot/start) или [запуск для тестирования изменений](boot/start-live). Затем роль PID 1 переходит выбранному менеджеру. В образе нет Nix CLI, nix-daemon и вычислителя Nix. Пакеты сохраняют исходные пути `/nix/store` внутри гостя.

Nixpkgs используется как источник пакетов. Штатный тестовый индекс содержит шесть имён на двух платформах. Для [личного проекта](docs/catalog.ru.md) можно вычислить и подписать локальный индекс из запрошенных имён и базовых программ. На x86-64 и ARM64 проверены загрузка, запуск программ `file` и `which`, служба с вызовом `file` и откат. Анализ Nami и условия лицензирования записаны в `../nit-next/docs/sources.ru.md`. Компоненты загрузки пока поступают из доверенных локальных сборок. Это ограничивает воспроизводимость образа между разными компьютерами.

## Собрать с нуля

На этом компьютере для сборки откройте Bash, перейдите в каталог проекта и выполните `source build/local-env.sh`. Файл с местными путями исключён из Git. На другом компьютере нужны три дерева рядом и следующие зависимости.

- Linux x86_64, Python 3.11+, GNU Make, Rust и Cargo с поддержкой `File::try_lock`, компилятор C, libzstd, libsodium, `file`, `ldd`, `patchelf`. Для нестандартных библиотек укажите `RUSTFLAGS="-L native=/путь/к/lib"`.
- `KERNEL` указывает на Linux 7.4 bzImage, `MODULES` на родителя каталога с версией ядра, `BUSYBOX` на статическую сборку x86_64. В госте нужны драйверы virtio-net и AF_PACKET. Сборщик читает `modules.builtin`, необжатые `.ko` и `.ko.xz`. Для серии консольных профилей нужен dinit с утилитами из той же установки.
- `QEMU` задаёт путь к `qemu-system-x86_64`. Для сравнительных измерений и специальных тестов требуется доступ к KVM.
- Для графики задайте `IWC`, `DWR_RATTLE`, `XKB_ROOT`, `WAYLAND_SCANNER`, `WAYLAND_INCLUDE`, `WAYLAND_LIB`, `XDG_SHELL`. Последняя переменная указывает на `xdg-shell.xml` из wayland-protocols. `XCURSOR_ROOT` опционально указывает на каталог темы курсора.
- Переопределения путей к проектам задают `NINIT_TREE`, `NIT_TREE`. Для архива пакетов есть `ARCHIVES`. Доверенные локальные исполняемые файлы обрабатываются с помощью `ldd`. Никогда не передавайте непроверенные файлы в качестве инструментов сборки.

```bash
make tools
make cache
```

При первом запуске без архивов используйте `make fetch` для базовых профилей или `make fetch-tools` для расширенного набора. Это отдельные сетевые операции. Команда `nit missing` определяет, каких метаданных не хватает для проверенных корневых пакетов и их зависимостей. Затем `nit closure` проверяет полный список и указывает, какие NAR нужны. [Загрузчик](tools/cache.py) обращается за недостающими файлами к cache.nixos.org, проверяет установку во временный каталог и только после успеха публикует данные в локальном кэше.

Для личного `system.nith` с дополнительными именами нужны `make local-sign nit-offline system-client`, локальные `nix` и `nix-store`, закреплённые исходники из `../nit-next/nixpkgs.json`. Команда `./nixith-vm fetch ФАЙЛ` готовит все программы для автономной ВМ, включая дополнительные.

Для своего проекта можно выполнить `python3 tools/cache.py --entry путь/к/system.nith` или передать `--lock путь/к/nit.lock`. Без флага `--fetch` обе команды работают локально. Переменная `ARCHIVES` задаёт каталог NAR, `NIT_METADATA_CACHE` задаёт каталог дополнительных narinfo (по умолчанию `build/narinfo`). Если задан `METADATA`, используется только он, запись туда и загрузка недостающих narinfo отключены. Запускайте команды от обычного пользователя.

```bash
make profiles SET=build/console-set
make check SET=build/console-set
make console SET=build/console-set PROFILE=apps
```

Для трёх консольных и двух графических вариантов выберите новый путь

```bash
make graphical SET=build/all-profiles
make check-graphics SET=build/all-profiles
```

Для всех шести профилей с расширенным списком пакетов используйте отдельный каталог

```bash
make workbench SET=build/new
make check check-console check-packages check-graphics SET=build/new
NIXITH_SET=build/new ./preview tools
```

Команды `make help` и [Makefile](Makefile) перечисляют дополнительные проверки. Сборка сохраняет существующие каталоги. На стенде предыдущие пять образов лежат в `build/preview`. Сохранённый BIOS ISO из `build/preview-iso` собран из той серии. Для просмотра замеров доступен `make report`.

## Проверки и ограничения

| Проверка | Как повторить и что подтверждено |
| --- | --- |
| [Загрузка и память](docs/startup.ru.md) | 20 запусков в KVM, время до консоли, DHCP и ответа о кадре |
| [Запросы из ВМ](docs/profile-packages.ru.md#запросить-новую-программу-из-гостя) | `make check-discover-profile` и `make check-discover-reverse`. Заявка, подписанные программы и личные службы на двух архитектурах |
| [Изменение программ](tests/vm_package_edit.py) | `make check-package-edit`. Добавление и удаление в Nith, применение и откат на двух платформах |
| [Правка конфигурации](tests/preview.py) | `make check-preview`. Изменённый hostname, отказ при изменённой версии пакета и сохранность старого образа |
| [Поиск в Nixpkgs](tests/nixpkgs_search.py) | `make check-nixpkgs-search` и `make check-vm-discover`. Отказы при повреждении списка или подписи в двух архитектурах |
| [Проверка до установки](tests/resolve_cli.py) | `make check-resolve`. Проверка имён и локальных архивов без сети и создания проекта |
| [Локальный каталог](tests/local_catalog.py) | `make check-catalog`. Проверка подписей, прав доступа, гонок и сбоев записи без загрузки ВМ и сети |
| [Смена платформы](tests/vm_retarget.py) | `make check-retarget`. Перенос ARM64 → x86-64 → ARM64, загрузка обоих результатов и побайтовое сравнение семи файлов |
| [Сохранение из ВМ ARM64](tests/vm_arm64_export.py) | `make check-arm64-export`. Один проект после штатного выключения и повторный запуск без порта |
| [Новые программы](tests/vm_extra.py) и [история](tests/vm_catalog_history.py) | `make check-extra`. С уже полученными архивами `file` и `which`, проверка службы из пакета, обоих режимов отката и загрузки без исходников |
| [Экспорт из гостя](tests/vm_export.py) | `make check-export`. Проверка канала virtio, большого файла с кириллицей, повторной загрузки и отказа при обрыве. Нужны те же подготовленные входы, что для `check-extra` |
| [Личный проект](tests/vm_personal.py) | `make check-project`. Создание без перезаписи, проверка входов, смена имени машины, новая служба, совместный откат, проверка сохранённого образа |
| [Перенос своих поколений](tests/vm_pack.py) | `make check-pack`. Два образа из локальной истории, упаковка без исходников и загрузка без каталога сборки |
| [Общий архив](docs/universal.ru.md) | `make check-universal`. Проверка повреждённых файлов и обеих архитектур из пустой папки |
| [Переносимая ВМ](docs/demo.ru.md) | `make check-demo` и `make check-demo-tcg`. Две сборки, проверка повреждённой копии и запуск из пустой папки без Nix и исходников |
| [Обычная сборка клиента](tests/system_client.py) | `make check-client`. Пример с jq, правка в vi, изменение списка команд и откат с проверкой исходного файла на хосте |
| [Пакеты и службы вместе](tests/vm_system.py) | `make check-system`. Прерывания на четырёх этапах, гибель родителя, отказ службы, недоступные архивы, замена пакета и откат обеих частей |
| [Изменение графа служб](tests/vm_live.py) | `make check-live`. Стабильный PID консоли, смена графа, отказ обязательной службы, восстановление, запрет на остановку консоли |
| [Приложения ARM64](tests/vm_cross.py) | `make check-cross`, `make check-cross-tcg` и `make check-cross-demo`. Установка, запуск службы, отказ при порче архива и установленного файла |
| [Сравнение с Rattle](tests/system_policy.py) | `make check-policy` с полным набором workbench и переменной `ENGINE`, указывающей на `nixith-policy`. Проверка 100 пар графов десяти профилей по исходникам и по скомпилированным планам |
| [Поколения ВМ](tests/vm_cli.py) | `make check-vm`. Временная история, сравнение без исходников, применение, аварийное выключение до приглашения, откат, повреждённые файлы и запуск без сети |
| [Личный профиль](docs/profile.ru.md) | `make check-user-profile`. Выбор программ и служб от UID 1000, перенос черновика, проверка Rattle, прерывание клиента и совместный откат |
| [Домашний каталог](docs/home.ru.md) | `make check-home`. Передача между x86-64 и ARM64, отмена, обрыв QEMU, предел 16 МиБ, отсутствие автоматической активации черновика |
| [Большой пакет](tests/vm_large_install.py) | `make check-large-install`. Отказ при нехватке места в гостевой tmpfs, повторная установка `qemu-user` и `which`, проверка ELF службой и откат |
| [Установка в консоли](tests/vm_packages.py) | `make check-nit`. Проверка NAR, установка в памяти, гонка клиентов, отказ при порче данных и откат без архивов |
| [Список пакетов](tests/selection.py) | `make check-packages`. Работа пяти программ в ВМ, экспорт двух записей и отказ при удалении обязательного пакета |
| [Консоль](tests/console.py) | `make check-console`. Справка, проверка пакетов и конфигурации, сравнение плана с работающим ninit, отказ при изменении индекса и lock |
| [Сравнение под нагрузкой](docs/performance.ru.md) | 128 запусков Linux 7.4 с TKG и без него, Wayland, воспроизведение звука и компиляция. По умолчанию выбран штатный EEVDF |
| [Восстановление](docs/rollback.ru.md) | GRUB на временном BIOS-диске, пробная загрузка, откат после аварии, ручное подтверждение |
| [Обновление](docs/update.ru.md) | `make check-updates SET=build/preview`. Подпись Ed25519, 15 отказов, смена поколения через kexec в памяти. После выключения обновление теряется |
| [Обновление на диске](docs/persistent.ru.md) | `make check-trial`. Подписанное поколение B, пять отказов, два обрыва до выбора B, автоматический откат и подтверждение |
| [Личный сеанс UEFI](docs/uefi.ru.md#личный-профиль) | `make check-user-uefi`, `make check-user-uefi-tcg`, `make check-user-uefi-build`. Подтверждены UID 1000, отказ без ожидаемого номера SMBIOS и воспроизводимость диска |
| [Загрузка UEFI](docs/uefi.ru.md) | `make check-uefi` и `make check-uefi-tcg`. OVMF и GRUB с GPT, запуск x86-64, откат в памяти и проверка неизменности образа |
| [Установка через UEFI](docs/uefi.ru.md#установка-на-одноразовый-диск) | `make check-user-uefi-install`. Виртуальный USB, семь проверок отказа, запись на пустой диск в памяти и повторная загрузка без USB |
| [Установка через BIOS](docs/installer.ru.md) | `make replay-iso`. Проверяется сохранённый ISO из `build/preview-iso`. Только новый временный файл диска, BIOS, без Secure Boot |
| [Планировщик](docs/scheduler.ru.md) | `make check-scheduler SET=build/preview`. Проверка классов Nith, контроллера Rust и возврата после его остановки. Эксперимент включается только в тестовой ВМ |
| [Звук](docs/audio.ru.md) | `make check-audio SET=build/preview`. ALSA snd_dummy и восстановление после вынужденного пропуска |
| [Ядра](kernel/README.ru.md) | Сборка из зафиксированных источников Linux 7.4 и Linux-TKG 7.4 для одинаковых условий |

До установки на реальную машину остаются постоянное хранение состояния, проверяемая поставка доверенных ключей и выпусков, аутентификация, поддержка оборудования и проверка постоянной установки на оборудовании. Эти эксперименты не изменяют активный системный профиль.
