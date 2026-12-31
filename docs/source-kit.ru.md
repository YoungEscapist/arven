# Source Kit для NixithOS Next

`./source-kit` готовит входы для одной сборки из локального Nixpkgs и проверяет их при переносе. Проект Nith задаёт выбор. `nit` на Rust сверяет подписи каталога и рецепта, затем вычисляет нужные файлы. Для вариантов `xxd-render` Rattle независимо проверяет выбор реализации. При подготовке и проверке программа не запускает сборщик пакета и не устанавливает пакеты.

Пока доступны два учебных рецепта на `x86_64-linux` и `aarch64-linux`. Они используют закреплённый Nixpkgs `1fbe61b5b2777efca71359c92e61e1a638760997`. Ключи относятся к этим примерам. В личном профиле `hello` берётся из бинарного кэша. Он указан в файле сборки. Его архивы в список исходных входов не входят.

## За минуту

В подготовленном дереве `nixith-next` используйте обычную учётную запись Linux. Нужны Python 3.11 или новее, соседние деревья `nit-next` и `ninit-next`, доступные сборочные инструменты проекта. Для первой подготовки программ выполните `make source-kit-tools`. В уже настроенном дереве программы лежат в `build/source-kit`.

~~~sh
source build/local-env.sh
./source-kit prepare configs/source/xxd-render.nith build/hex.zip
./source-kit check build/hex.zip
./source-kit plan build/hex.zip
./source-kit export build/hex.zip build/hex.nxsrc
./source-lab --load build/hex.nxsrc --print-build-lock
~~~

Для каждого результата выбирайте свободное имя. `--print-build-lock` у Source Lab выводит файл сборки без запуска QEMU. Открыть тот же проект в гостевой системе можно через `./source-lab --load build/hex.nxsrc`. Сама лаборатория работает на Linux 7.4.0 с ninit. Она использует свои проверенные выходы и принимает только один из восьми известных проектов. При загрузке проект не применяется автоматически.

Для нового набора входов нужны локальные данные. Для x86-64 это закреплённые инструменты Nix и статический BusyBox. Вариант ARM64 использует подготовленный локальный кэш `ARM64_INPUTS` и клиент `NIT_BUILD_CACHE` из `make nit-build-cache`. Если нужна сборка `xxd-include`, требуется закреплённый файл `pkgs/by-name/li/libvmaf/xxd.nix`. Сетевой загрузки нет. Полученный ZIP можно проверить на подготовленной машине без Nix и QEMU.

## Готовые примеры

В комплекте есть две папки по имени архитектуры. В каждой находятся следующие проекты.

| Имя | Настройка | Что получит пользователь | Входов без готового xxd |
| --- | --- | --- | --- |
| `hex` | `c_array = false` | `xxd-render` записывает шестнадцатеричную строку | 2 |
| `array` | `c_array = true` | Та же команда записывает массив на C, добавляется зависимость `xxd-include` | 4 |
| `include` | `header = false` | `xxd-include` создаёт массив из двоичных данных | 3 |
| `header` | `header = true` | Дополнительно доступна команда `xxd-header` | 4 |

* `.zip` содержит нормализованный `options.nith`, `build.lock`, список `inputs.tsv`, подписанные данные в `meta` и только выбранные входы в `inputs`.
* `.lock` фиксирует точный вариант, архитектуру, ключи, параметры и зависимости. Если отправитель сообщил, какая сборка нужна, используйте проверенную копию через `--require-build-lock`.
* `.nxsrc` — выбор для Source Lab. Он не содержит файлов сборщика. `source-kit prepare` заново вычисляет все семь файлов проекта и принимает только полное совпадение.
* В `-reuse.zip` вместо исходников базового пакета используется ранее проверенный NAR. В таком варианте `include-reuse.zip` содержит один вход длиной 1176 байт. У `hex` нет зависимости от `xxd-include`.

После распаковки комплекта задайте путь к папке с примерами и проверьте контрольные суммы. В этих командах `D` указывает на каталог, содержащий `SHA256SUMS`.

~~~sh
D=/mnt/data/NixithOS-Next-Input-Kits-7.4-r1
(cd "$D" && sha256sum -c SHA256SUMS)
K="$D/x86_64-linux"
./source-kit check "$K/array.zip" --require-build-lock "$K/array.lock"
./source-kit plan "$K/array-reuse.zip" --require-build-lock "$K/array.lock"
./source-kit export "$K/array.zip" build/selected.nxsrc
./source-lab --load build/selected.nxsrc --require-build-lock "$K/array.lock"
~~~

В последней команде запускается ВМ. Если есть только `source-lab.pyz` выпуска r2, из его каталога можно открыть готовый проект командой `python3 -I source-lab.pyz --load "$K/array.nxsrc" --require-build-lock "$K/array.lock"`. Перед запуском сверьте контрольную сумму самого `source-lab.pyz` с доверенной копией.

## Перенос в другую папку

~~~sh
./source-kit unpack "$K/array.zip" build/array-copy
./source-kit check build/array-copy --require-build-lock "$K/array.lock"
./source-kit pack build/array-copy build/again.zip
cmp "$K/array.zip" build/again.zip
~~~

Для комплекта поддерживается обычный ZIP без сжатия, с фиксированными путями, временем и правами. `pack` восстанавливает каноническую запись. Сторонний архиватор может изменить формат полей. `source-kit` откажется принимать такой ZIP. Для изменения параметров сохраните отдельную копию `options.nith` и запустите `prepare` с новым путём назначения.

## Как повторно использовать выход

~~~sh
./source-kit prepare "$K/header.nxsrc" build/reuse.zip \
  --require-build-lock "$K/header.lock" --reuse-base build/xxd-include-0.1.nar
./source-kit check build/reuse.zip --output-nar build/xxd-include-0.1.nar \
  --header-nar build/xxd-header-0.1.nar
~~~

Для этих команд нужны уже подготовленные файлы NAR выбранной архитектуры. `--reuse-base` проверяет базовый NAR по отдельному подписанному рецепту. `--output-nar` сверяет результат основной команды. `--header-nar` используется только при `header = true`. Проверяются размер, хеш и ссылки на пути хранилища. Повторное использование выхода меняет набор входов, при этом `build.lock` остаётся прежним.

## Проверка в разработке

`make check-source-kit` проверяет перенос, отказы и запись без замены занятого имени. Для проверки одного или нескольких ZIP одной архитектуры в госте используйте

~~~sh
make check-source-kit-vm KERN_KIT=/path/to/kit SOURCE_KIT_INPUTS="$D/x86_64-linux/*.zip"
make check-arm64-source-kit-vm SOURCE_KIT_INPUTS="$D/aarch64-linux/*.zip"
~~~

Для программной эмуляции x86-64 укажите `SOURCE_TCG=1`. Для путей с пробелами передавайте их отдельными аргументами в `python3 tests/vm_source_kit.py`. Образ ВМ содержит проверенные копии файлов с доступом только для чтения. Процесс с UID 1000 заново компилирует параметры Nith, сверяет выбор пакетов, файл сборки и список входов, затем проверяет отказ при изменённом файле сборки и повреждении рабочей копии входа. Команды из проекта в этом тесте не запускаются. Подключённых дисков и сети нет.
