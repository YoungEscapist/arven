# Workstation из одного проекта Nith

В [System r2](results/workstation-7.4/system-r2.ru.md) одна точка входа задаёт значения для установщика, подключает службы ninit и выбирает команды в интерактивной оболочке. Из того же проекта получается план для симулятора `doas-rs`.

| Где смотреть | Что там находится |
| --- | --- |
| [`configs/console/next.nith`](../configs/console/next.nith) | Консоль, имя `nixith-next`, русский интерфейс, локаль `ru_RU.UTF-8`, Москва, 59 команд uutils, три правила для `demo` |
| [`configs/console/next-iwc.nith`](../configs/console/next-iwc.nith) | Рабочий стол IWC, имя `nixith`, английский интерфейс, локаль `en_US.UTF-8`, UTC, команды `cat`, `od` и `sha512sum` из uutils. Симулятор отключён |
| [`configs/console/next-tools.nith`](../configs/console/next-tools.nith) | Консоль, 64 команды uutils, три правила для `demo` и сохранение редактируемой копии в домашнем каталоге |
| [`configs/console/next-personal.nith`](../configs/console/next-personal.nith) | System r7, начальный выбор пакетов из автономного каталога, 74 команды uutils |
| [`configs/console/next-utilities.nith`](../configs/console/next-utilities.nith) | System r6, консоль, 74 команды uutils, сравнение проектов и временная оболочка |
| [`configs/console/next-shell.nith`](../configs/console/next-shell.nith) | System r5, 69 команд uutils, выбор утилит в установщике и в сохранённом проекте |
| [`configs/console/next-listing.nith`](../configs/console/next-listing.nith) | System r4, консоль, 69 команд uutils, сравнение правил двух проектов для своего UID |
| [`configs/console/workstation.nith`](../configs/console/workstation.nith) | Общий граф загрузки, консоли, пользовательского сеанса и сети |
| `/etc/nixith/system/next.nith` | Проверенная копия выбранного проекта в установленной ВМ |
| `/run/nixith-settings/` | Фактические настройки сеанса после выбора в TUI |
| `~/profile.nith` | Отдельный пользовательский проект пакетов и служб |

## Быстрая проверка

В подготовленном дереве проекта от обычного пользователя выполните

~~~sh
./preview workstation --edition system --source
./preview workstation --edition system --check
./preview workstation --edition system --vm next-r2
~~~

Для альтернативного профиля замените `system` на `system-iwc` и выберите новое имя машины. Установщик работает в терминале в обеих версиях. Сетевой адаптер можно добавить флагом `--network`. Первоначальный выбор «Консоль» или «IWC» можно изменить перед установкой. «Авто» учитывает флаг `--desktop`. В консоли доступна команда `desktop`, F12 возвращает из IWC. Завершайте сеанс командой `off`, чтобы сохранить личный диск.

После входа в систему выполните `nixith system`. Команда показывает [значения из образа и сохранённый выбор](results/workstation-7.4/system-r2/settings.png), доступность uutils и режим симулятора. Параметр `network` означает режим запуска Ethernet, фактическое состояние смотрите через `net status`. Поле `language` описывает язык установщика. Формат вывода программ зависит также от локали. Увидеть начальный проект можно через `nixith system source`. В [этом примере](results/workstation-7.4/system-r2/overrides.png) в установщике изменили имя компьютера и выбрали консоль вместо IWC.

Можно проверить, что программа видит тот же проект, что и сборщик. Для вывода используйте свободное имя каталога.

~~~sh
p=/etc/nixith/system/next.nith
nith system --no-packages "$p" out
cat out/settings
nith compile /etc/nixith/console.nith units
busybox cmp out/services/plan units/plan && echo OK
busybox cmp out/etc/nixith/uutils.plan /etc/nixith/uutils.plan && echo OK
~~~

В [System r3](results/workstation-7.4/system-r3.ru.md) после входа под `demo` достаточно `doas-rs diff-self --nith /etc/nixith/system/next.nith`. Так же можно проверить сохранённый проект. Симулятор пропускает импорты и берёт данные об учётных записях из самой ВМ. Для другого логина [подготовьте свой файл](access.ru.md#проверить-один-файл-nith).

В версии `system` проверьте также `doas-rs preview-self out/etc/nixith/access.plan`. Для сменённого логина подготовьте [свой пример](access.ru.md#проект-для-своего-логина). В версии `system-iwc` команда `nith access "$p"` покажет `none`. В ней нет программы `doas-rs` и установленного файла `access.plan`.

В [System r4](results/workstation-7.4/system-r4.ru.md) команда `doas-rs diff-self --between-nith a.nith b.nith -- /bin/id -u` сравнивает один запрос в двух проектах. Ей не нужна подходящая установленная таблица правил. На каждой стороне используется текущее имя пользователя из системного `/etc/passwd`. [Пример для нового логина](access.ru.md#сравнить-два-предложения-после-смены-логина) можно выполнить без создания каталога проекта.

## Сохранение проекта в System Tools

У [этой сборки](results/workstation-7.4/system-tools.ru.md) отдельные ISO и каталог ВМ. В подготовленном дереве проекта выполните

~~~sh
./preview workstation --edition system-tools --source
./preview workstation --edition system-tools --check
./preview workstation --edition system-tools --vm tools74
~~~

В гостевой консоли сравните два варианта

~~~sh
nixith system save base
nixith system save --installed mine
nixith system plan ~/base/next.nith
nixith system plan ~/mine/next.nith
~~~

В `base` остаются значения из образа. Ключ `--installed` подставляет в `mine` семь настроек из установщика, сохраняя службы, список uutils, шаблоны учётных записей и учебные правила. [Пример с другим языком интерфейса](results/workstation-7.4/system-tools/saved.png). Логин, пароль, статический IP, файлы личного профиля и фраза диска в эти каталоги не попадают. Режимы `auto` и `static` пока нельзя выразить в схеме установочных параметров. В таких сеансах сохраните базовую копию без `--installed` и укажите нужный режим в TUI во время установки.

Первый символ имени папки должен быть строчной латинской буквой. Дальше разрешены строчные латинские буквы, цифры и дефис. Предел составляет 32 символа. Клиент проверяет копию через Nith и публикует новый каталог одной операцией без замены существующего имени. Проект доступен из домашней папки и при выборе другого логина в установщике. Учебные правила для `demo` при этом не действуют.

Для локальной сборки служит `make workstation-system-tools KERN_KIT=/path/to/kit`. Укажите свободный каталог в `SYSTEM_TOOLS_ISO`, если `build/next-tools-7.4/kit` уже занят. Цель `make check-workstation-system-tools` с тем же каталогом проверяет оба слоя образа, сохранение проекта, холодную перезагрузку, смену логина и поведение со статическим IPv4. Отдельная проверка в госте [отключает доступ к личному каталогу nit](results/workstation-7.4/system-tools/recovery.png) и подтверждает, что системный проект можно прочитать, сохранить и сравнить.

## Изменить копию проекта внутри ВМ

Выберите свободное имя, чтобы сохранить копию под своим UID. Скопируйте весь каталог, включая импортированные службы и шаблоны, если они есть.

~~~sh
busybox cp -r /etc/nixith/system my-system
busybox vi my-system/next.nith
nixith system plan my-system/next.nith
~~~

[План](results/workstation-7.4/system-r2/diff.png) сравнивает проект с начальным проектом образа. Команда покажет добавленные и удалённые программы uutils и шаблоны, смену настроек, включение и отключение симулятора, изменение правил даже при том же количестве строк. Аргументы правил в сводке не печатаются. Если есть изменения, для применения нужен новый образ. `nixith system apply` отсутствует. Команды `nixith plan` и `nixith apply` относятся к отдельному профилю пакетов и служб пользователя.

Для проверки клиент вызывает установленный `/bin/nith` с правами текущего пользователя. Во временном каталоге в памяти он компилирует копию штатных служб и проект, сравнивает планы служб и файлы с правилами доступа и списком uutils. Системные файлы и журнал пользовательских поколений остаются без изменений. Команда не запрашивает у PID 1 список работающих процессов. Снимок процессов личных служб даёт `nixith ps`.

## Начальные настройки TUI

Внутри `system { … }` можно указать одно или несколько полей

~~~nith
setup = {
    language = ru
    locale = "ru_RU.UTF-8"
    timezone = "Europe/Moscow"
    keyboard = "us,ru"
    network = dhcp
    utilities = uutils
    personal = [fd, jq]
}
~~~

`language` принимает `ru` и `en`. Доступны `C.UTF-8` и [локали образа](../console_install/locales.txt), [раскладки](../console_install/keymaps.txt), `UTC` и города из каталога часовых поясов, поставляемого с установщиком. Для `network` доступны `dhcp` и `manual`. Ручной режим не настраивает адрес автоматически. Для фиксированного IPv4 заполните поля в установщике. Логин, пароль, фраза LUKS2, выбор диска и подтверждение записи остаются в TUI.

Если отдельное поле не указано, установщик выбирает своё начальное значение. В отчёте оно отмечено `(wizard)`. В режиме текстового ASCII-интерфейса используется английский язык. Для сборки без блока `setup` сохраняется заголовок `nith-system-1`.

## Выбор утилит для оболочки

С [System r5](results/workstation-7.4/system-r5.ru.md) восьмое сохраняемое поле `system.setup.utilities` задаёт начальный выбор на странице «Система». Допустимы `busybox` и `uutils` без кавычек. Блок `system.uutils` по-прежнему задаёт список команд в образе. При пустом или пропущенном списке сборщик отклоняет явное `utilities = uutils`. Выбор BusyBox совместим с любым из этих вариантов. Если поле отсутствует, мастер предлагает uutils при наличии команд и BusyBox при их отсутствии.

В установленной системе `nixith system` показывает настройку образа и выбор пользователя, а ниже — число доступных команд и действующий режим. Для `nixith system save --installed mine` берётся сохранённое значение. Временный запуск аварийной оболочки его не подменяет. Чтобы увидеть разницу, отредактируйте `mine/next.nith` и выполните `nixith system plan mine/next.nith`. Для повторной установки передайте сборщику весь проект вместе с `workstation.nith` и каталогом `etc`. Имя пользователя и пароли выбирают заново.

Для проверки на машине сборки укажите в `KERN_KIT` каталог проверенной сборки KernShuffle для Linux 7.4.0. Выполните

~~~sh
export KERN_KIT=/path/to/kit
make workstation-system-r5 SYSTEM_R5_ISO=build/new-r5
make check-workstation-system-r5 SYSTEM_R5_ISO=build/new-r5
make check-workstation-shell-rebuild SYSTEM_R5_ISO=build/new-r5
~~~

Оба [проекта из проверки](results/workstation-7.4/system-r5-projects.ru.md) пригодны для новой сборки. Последний тест меняет язык на английский и выбирает BusyBox в изолированной ВМ. Он считывает из консоли четыре файла проекта и сверяет каждый байт с ожидаемым содержимым. Затем из проверенных файлов собирается второй ISO. На другом пустом виртуальном диске тест проверяет начальные значения мастера, рабочую оболочку и повторный экспорт проекта.

## Сравнение и временная оболочка

В [System r6](results/workstation-7.4/system-r6.ru.md) можно проверить, что выбрано в мастере, и попробовать другой список команд. Начните в домашнем каталоге с новыми именами `base` и `mine`.

~~~sh
nixith system save base
nixith system save --installed mine
nixith system plan --installed mine/next.nith
nixith system diff base/next.nith mine/next.nith
~~~

Команда `plan` по умолчанию сравнивает проект с конфигурацией ISO. Ключ `--installed` подставляет восемь настроек установленной системы. Для статической сети в сравнении появляется только режим `static`, без адресов. Сохранить его через `save --installed` пока нельзя. Исходный проект по-прежнему доступен через `save`.

Команда [`diff`](results/workstation-7.4/system-r6/compare.png) сравнивает скомпилированные значения двух проектов. Комментарии и форматирование не влияют на результат. Оба проекта должны соответствовать поддерживаемому графу ninit и шаблонам `etc`. Команды просмотра не применяют изменения.

В копии профиля r6 можно исключить `cat` из списка uutils.

~~~sh
busybox sed 's/ cat, / /' base/next.nith >base/small.nith
nixith system diff base/next.nith base/small.nith
nixith system shell base/small.nith
~~~

При приглашении [`tools>`](results/workstation-7.4/system-r6/shell.png) выполните

~~~sh
busybox readlink $(command -v cat)
busybox readlink $(command -v ls)
expr 11 + 12
exit
~~~

Для `cat` ожидается `/bin/busybox`, для `ls` — `/libexec/uutils/ls`. Встроенные команды оболочки имеют приоритет. Если нужного варианта uutils нет в образе, проверка останавливается до запуска оболочки. Для редких утилит BusyBox можно явно указывать `busybox ИМЯ`.

Дочерний процесс работает под UID 1000, использует отдельный PATH без личного профиля пакетов и не запускает сценарии входа или выхода из основного сеанса. В восстановлении разрешён только BusyBox. `exit` возвращает в родительскую оболочку, а `echo 'exit 37' | nixith system shell base/small.nith` передаёт вызывающему коду статус 37. **Изменения файлов сохраняются.** Настройки служб, сети и прав эта команда не применяет.

[Четыре проекта для проверки](results/workstation-7.4/system-r6-projects.ru.md) охватывают 74 и три команды с обоими вариантами приоритета. В подготовленном дереве сборки доступны такие цели.

~~~sh
make workstation-system-r6 SYSTEM_R6_ISO=build/new-r6
make check-workstation-system-r6 SYSTEM_R6_ISO=build/new-r6
make check-workstation-subset-rebuild SYSTEM_R6_ISO=build/new-r6
~~~

Последний тест переносит четыре публичных файла через экран гостя, сокращает список до `cat`, `dir` и `expr`, собирает второй образ и заново устанавливает его в чистой ВМ. Проверяются английский интерфейс, выбор BusyBox, запуск `expr` из uutils в дочерней оболочке и отказ для отсутствующего `ls` из uutils.

## Пакеты при первом входе

В [System r7](results/workstation-7.4/system-r7.ru.md) можно задать начальный выбор программ для единственной учётной записи UID 1000. В рамках Workstation образ уже содержит архивы и подписанные сведения о доступных пакетах. `nith system --no-packages` передаёт мастеру только выбор из трёх дополнительных имён. Мастер использует семь проверенных черновиков и базовый профиль.

| Поле в `system.setup` | Результат в мастере |
| --- | --- |
| `personal = [fd, jq]` | В [разделе программ](results/workstation-7.4/system-r7/preset.png) отмечены `fd` и `jq` |
| `personal = [tree]` | Отмечен только `tree` |
| `personal = []` | Остались базовые `hello` и `ripgrep`. Отдельный профиль ISO отключён |
| Поле отсутствует | Сохраняется прежнее поведение мастера, включая профиль ISO при его наличии |

Можно выбрать любую комбинацию `fd`, `jq` и `tree` без кавычек, в любом порядке и без повторов. В заголовке `nith-system-2` ключ `personal` следует после `utilities`. Значение содержит отсортированные ASCII-имена через запятую или `none` для пустого списка. Мастер разрешает поменять выбор до подтверждения диска.

При [первом входе](results/workstation-7.4/system-r7/first-login.png) введите `view` для просмотра или нажмите Enter, чтобы оставить выбранный набор черновиком. Применение профиля требует явного `apply`. Базовый профиль не вызывает дополнительного запроса. Для уже созданной домашней папки черновик повторно не копируется.

~~~sh
nixith system save --installed mine
nixith system plan --installed mine/next.nith
nixith system packages mine/next.nith
nixith plan
~~~

`plan --installed` сравнивает значения из проекта с выбором в мастере. Для проектов с полем `personal` учитывается девятая настройка, доступная через `/run/nixith-settings/personal` с правами `0440` и владельцем `root:1000`. Файл содержит только названия предложенных программ или специальное значение `none` либо `iso`. Старые проекты сохраняют прежний состав экспорта. При ручном выборе [отдельного профиля ISO](workstation-profile.ru.md) вместо объявленного списка `save --installed` отказывает. Получить исходный проект по-прежнему можно командой `save` без ключа.

`nixith system packages FILE` загружает проверенный проект, выбирает штатный черновик и вызывает автономный `nit plan` для его lock-файла. Программа проверяет соответствие подписанному каталогу и показывает изменения относительно активного поколения пакетов. Она не включает службы, не редактирует `~/profile.nith` и не переносит его в системный проект. Для этой проверки нужен исправный личный сеанс. Если в проекте нет явного списка, команда попросит его указать.

`nixith plan` учитывает пакеты и службы из `~/profile.nith`. Проверьте этот план перед `nixith apply`. После [применения](results/workstation-7.4/system-r7/active.png) и [отката](results/workstation-7.4/system-r7/rollback.png) настройка мастера будет прежней.

[Проекты с разными наборами](results/workstation-7.4/system-r7-projects.ru.md) пригодны для новой сборки. В подготовленном дереве сборки доступны команды

~~~sh
make workstation-system-r7 SYSTEM_R7_ISO=build/new-r7
make check-workstation-system-r7 SYSTEM_R7_ISO=build/new-r7
make check-workstation-personal-rebuild SYSTEM_R7_ISO=build/new-r7
~~~

Архив с девятью вариантами можно получить через `make workstation-system-r7-projects`. Укажите свободное имя в `SYSTEM_R7_PROJECTS`. Сверить ZIP можно по [контрольной сумме выпуска](results/workstation-7.4/system-r7-projects.sha256).

Тест `check-workstation-personal-rebuild` снимает обе галочки, переносит четыре публичных файла через экран ВМ и собирает второй образ с `personal = []` и отдельным шаблоном ISO. Вторая установка должна оставить только базовый профиль, не активировать шаблон и вернуть те же четыре файла. В отдельной ВМ проверяется ручное включение шаблона, сохранение его черновиком и отказ от неполного экспорта через `save --installed`.

## Своя сборка

В каталоге `configs/console` сделайте копию `next.nith` со свободным именем. Для проекта в другой папке скопируйте туда и `workstation.nith`, а при наличии поля `etc` перенесите указанные в нём шаблоны из `configs/console/etc/`. Эти файлы относятся к системе в ВМ. Не используйте файлы учётных записей компьютера.

Поменяйте `hostname` и `desktop`. Значение `desktop` принимает `console` или `iwc`. В `uutils` допустимы только [проверенные имена](uutils-checks.ru.md#выбор-команд-через-nith). Пустой список оставляет штатные команды базовой оболочки. Чтобы убрать симулятор, задайте `access = { provider = none }` или удалите поле `access` целиком.

~~~sh
source build/local-env.sh
make -s workstation-plan WORKSTATION_SYSTEM=configs/console/mine.nith
make workstation-system KERN_KIT=/path/to/kit WORKSTATION_SYSTEM=configs/console/mine.nith SYSTEM_ISO=build/mine
make check-workstation-system WORKSTATION_SYSTEM=configs/console/mine.nith SYSTEM_ISO=build/mine
./preview workstation --kit build/mine --vm mine
~~~

План не создаёт образ и не запускает службы. Для сборки нужны проверенный терминальный архив, его исходное ядро и [комплект KernShuffle](kernshuffle.ru.md) для Linux 7.4.0. Существующий каталог образа сборщик не заменяет. Сборка не меняет уже установленные ВМ.

Проект Workstation использует `nith system --no-packages`. Базовые программы предоставляет проверенный образ. Выбор личных пакетов из Nixpkgs по-прежнему проходит через `nit`. Для проекта с системным `packages` существует [отдельный режим](system.ru.md).

## Что проверяет сборщик

1. Компилятор разбирает проект и выдаёт службу загрузки с зависимостями, настройки и планы. `ninit --check` проверяет полученный граф. В варианте Workstation поддержан штатный граф с запуском сети после входа. Произвольные службы из другой конфигурации в этот установщик не попадают.
2. В заголовке `nith-system-2` установщик получает имя компьютера, начальный режим входа и значения из `setup`. Сборщик и мастер проверяют поля по тем же каталогам. Пользователь выбирает диск и задаёт пароли в TUI. Имя пользователя и параметры установщика можно изменить независимо от проекта.
3. Правила из `access.plan` проходят проверку симулятором и сверку с Rattle. В установочный образ допускаются только отключённый режим и симулятор. Для проверки PAM и sudo-rs есть [отдельный стенд](access-console.ru.md).
4. Сборщик создаёт чистую копию проекта из разобранных полей, штатных служб и проверенных шаблонов учётных записей. Её повторный экспорт должен совпасть с исходным по каждому файлу. В гостя не переносятся комментарии из частного проекта и дополнительные файлы `etc`.
5. [Проверка образа](../tests/workstation_access_image.py) читает обе начальные файловые системы, сверяет содержимое, режимы, SHA-256 программ и ссылки команд. Код из проверяемого образа на хосте не выполняется.

## Проверки в виртуальной машине

`make check-workstation-system-vm` устанавливает основной пример на анонимный зашифрованный диск. После двух загрузок пользователь с UID 1000 сравнивает [собранные заново планы](results/workstation-7.4/system-r2/settings.png) с исходным графом и установленными файлами. `make check-workstation-system-iwc` проверяет автоматический вход в IWC и изменение предпочтений перед записью. `make check-workstation-system-region` проверяет русский язык, статический IPv4, вывод сети, раскладку US/DE в Foot и сохранение личного профиля в виде черновика. Для программной эмуляции доступен `SYSTEM_TCG=1`. Обоим тестам нужны образы из соответствующих примеров.

Для переносимого комплекта `make workstation-system-kit` принимает проверенные образы [System r2](results/workstation-7.4/system-r2.sha256), [предыдущего r1](results/workstation-7.4/system-r1.sha256), [System Tools](results/workstation-7.4/system-tools.sha256), [System r3](results/workstation-7.4/system-r3.sha256), [System r4](results/workstation-7.4/system-r4.sha256), [System r5](results/workstation-7.4/system-r5.sha256), [System r6](results/workstation-7.4/system-r6.sha256) и [System r7](results/workstation-7.4/system-r7.sha256). У Tools есть отдельная цель `make workstation-system-tools-kit`. Для нового образа используйте `make workstation-system-r7`, `make check-workstation-system-r7` и `make workstation-system-r7-kit`. Для своей сборки используйте `--kit`. Проверка переноса охватывает запуск рабочего стола, сохранение, архивирование, независимое восстановление и повторную компиляцию системного и личного проектов.
