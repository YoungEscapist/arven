# Четыре проекта для System r6

Каждый каталог содержит четыре публичных файла для NixithOS Next с Linux 7.4.0 и ninit. Файл `next.nith` описывает систему, `workstation.nith` задаёт граф служб, а `etc/passwd` и `etc/group` содержат штатные шаблоны учётных записей. Реальных учётных данных в архиве нет.

| Проект | Язык мастера | Приоритет в оболочке | Команд uutils в образе |
| --- | --- | --- | --- |
| `uutils` | Русский | uutils | 74 |
| `busybox` | Английский | BusyBox | 74 |
| `minimal` | Английский | BusyBox | 3 |
| `minimal-uutils` | Английский | uutils | 3 |

`uutils` содержит нормализованную конфигурацию выпуска. `busybox` получен через `nixith system save --installed transfer` в тестовой ВМ. В `minimal` список сокращён до `cat`, `dir` и `expr`. Из него собран второй ISO. После установки на чистый виртуальный диск повторный экспорт совпал с этим проектом побайтно. В `minimal-uutils` изменена только строка `utilities = uutils`. Этот вариант проверен в дочерней оболочке второго образа.

Язык установщика и системная локаль задаются отдельно. Во всех проектах используются `ru_RU.UTF-8`, `us,ru` и `Europe/Moscow`. Правила `doas-rs` для шаблона `demo` работают в симуляторе. Они не выдают прав и не передаются другому логину.

## Проверить и собрать

Для сборки нужны подготовленное дерево `nixith-next` и локальные входы Workstation. Распакуйте архив в новый каталог. Из папки `system-r6-projects` выполните

~~~sh
sha256sum -c SHA256SUMS
project="$PWD/minimal/next.nith"
~~~

В том же терминале перейдите в каталог `nixith-next`. Замените `/path/to/kit` на путь к проверенной сборке KernShuffle с ядром 7.4.0. От обычного пользователя выполните

~~~sh
source build/local-env.sh
make -s workstation-plan WORKSTATION_SYSTEM="$project"
make workstation-system KERN_KIT=/path/to/kit WORKSTATION_SYSTEM="$project" SYSTEM_ISO=build/my-r6-iso
./preview workstation --kit build/my-r6-iso --check
./preview workstation --kit build/my-r6-iso --vm my-r6
~~~

Выберите свободные каталог образа и имя ВМ. Установщик стирает целевой диск. Используйте пустой виртуальный диск и тестовые данные. Физические диски и общие каталоги хоста оставьте отключёнными.

## Попробовать три команды

В консоли установленной ВМ `minimal` сохраните проект в новый каталог и поменяйте только приоритет программ.

~~~sh
nixith system save --installed mine
busybox sed 's/utilities = busybox/utilities = uutils/' mine/next.nith >mine/try.nith
nixith system diff mine/next.nith mine/try.nith
nixith system shell mine/try.nith
~~~

При приглашении `tools>` выполните

~~~sh
busybox readlink $(command -v expr)
expr 11 + 12
exit
~~~

Ожидаются `/libexec/uutils/expr` и `23`. Утилиту `readlink` запускаем через BusyBox, поскольку она не входит в тройку. После `exit` вернётся исходный PATH. Рабочие файлы сохранятся. Для изменения состава самого образа нужна новая сборка.
