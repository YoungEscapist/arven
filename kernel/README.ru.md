# Сравнение Linux 7.4 и Linux-TKG 7.4

Стенд использует [стабильный выпуск Linux 7.4](https://cdn.kernel.org/pub/linux/kernel/v7.x/) и три набора изменений [linux-tkg для 7.4](https://github.com/Frogging-Family/linux-tkg/tree/f5b7a927c5778deb3b80e6b26ffeab937849d4c5/linux-tkg-patches/7.4) на ревизии `f5b7a927c5778deb3b80e6b26ffeab937849d4c5`. Контрольные суммы закреплены в [build.py](build.py). Обычный вариант собран из архива без изменений. Для второго варианта применены `glitched-base`, `glitched-cfs` и `glitched-eevdf-additions` по порядку. Это конкретная конфигурация TKG с EEVDF и ZENIFY. В ней нет BORE, PRJC или сторонних драйверов видеокарт.

Файл [guest.config](guest.config) задаёт параметры для `make allnoconfig`. Для обоих ядер выбраны x86_64, 1000 Гц, динамическое вытеснение, cgroups v2, sched_ext, BTF, virtio, виртуальная звуковая карта и консоль ttyS0. Проверка отклоняет расхождения любых включённых параметров, за исключением метки выпуска и `CONFIG_ZENIFY`. Итоговые `config` и `provenance.json` сохраняются отдельно для каждой сборки. Обе предназначены для QEMU. Оборудование рабочего компьютера в конфигурацию не включалось.

## ARM64 для QEMU virt

Отдельный [конфиг](arm64.config) задаёт GICv3 и последовательную консоль PL011. [Сборщик](arm64.py) принимает тот же архив Linux 7.4 без патчей. Требуются Clang с поддержкой AArch64, набор GNU binutils для `aarch64-unknown-linux-gnu` в `build/arm-toolchain/binutils` и хостовые средства Kbuild. На этом стенде использованы Clang 21.1.8 и GNU ld 2.46. Новый [набор для сборки](../docs/arm64-build.ru.md) позволяет использовать собственные библиотеки binutils, для него задайте `--toolchain build/arm-tools-standalone`.

~~~sh
source build/local-env.sh
source build/linux74/env.sh
python3 kernel/arm64.py --source build/linux74/linux-7.4.tar.xz \
  --toolchain build/arm-toolchain --output build/my-kernel --jobs 5
~~~

Папка результата должна быть новой. В ней появятся `Image`, `.config`, `provenance.json` и каталог `include`. Для проверки и сохранения готового дерева сборки можно добавить `--from-build /путь/к/KBUILD_OUTPUT`. Этот режим предназначен для доверенного дерева. Он проверяет архив, версию, параметры конфигурации, заголовок ARM64 и контрольную сумму набора заголовков. Подтверждение происхождения уже скомпилированного кода остаётся ответственностью сборщика.

Готовый комплект для [консольной ВМ](../docs/arm64.ru.md) хранится в `build/arm-toolchain/kernel`. Его `Image` имеет SHA-256 `c252e33dcd4b662e18ea3048e26b40359bc03573a2d1218548529f8a00ef16cf`. В сборке программ используется набор из 999 заголовков этого же ядра.

### Дополнительный порт для экспорта проекта

Для передачи проекта из гостя предусмотрена отдельная сборка ядра Linux 7.4.0. Ключ `--export-port` добавляет к базовым параметрам [фрагмент для Virtio](arm64-export.config). Драйверы `virtio_mmio` и `virtio_console` встроены в ядро. Консоль пользователя остаётся на PL011 в `/dev/ttyAMA0`. Порт для экспорта появляется только при явном подключении `virtio-serial-device` и `virtserialport` в QEMU. Этот вариант не включает сетевые адаптеры, драйверы дисков и общих каталогов.

Если каталога `kernel-export` ещё нет, его можно собрать из корня проекта от обычного пользователя. Для временных файлов Kbuild на стенде хватает места в `/dev/shm` с разрешённым выполнением программ.

~~~bash
(
  source build/local-env.sh
  source build/linux74/env.sh
  export TMPDIR=/dev/shm
  nice -n 14 python3 kernel/arm64.py --source build/linux74/linux-7.4.tar.xz \
    --toolchain build/arm-tools-standalone --output build/arm-tools-standalone/kernel-export \
    --export-port --jobs 5
)
~~~

На стенде контрольная сумма SHA-256 файла `build/arm-tools-standalone/kernel-export/Image` равна `96e05dd4ddc51f0376838d6893ab00861bfbfafbb9b7ffe295ef8d7b8dcc46dc`. Все 999 заголовков совпали с базовым вариантом.

В `provenance.json` поле `fragment` содержит SHA-256 исходного `arm64.config`. Поле `export_fragment` добавляется только для варианта с портом. Для сохранения его готового дерева сборки укажите оба ключа `--from-build` и `--export-port`. При несовпадении выбранного варианта с `.config` сборщик остановится до публикации результатов. Обычная сборка по-прежнему использует только `arm64.config`.

## Подготовка

Выполняйте из корня проекта от обычного пользователя. Нужны компилятор C с поддержкой x86_64, GNU Make, binutils, flex, bison, m4, perl, bc, patch, tar, xz, gzip, pkg-config, pahole и заголовки для libelf и zlib. На стенде использованы GCC 16.2.0, GNU binutils 2.46, GNU Make 4.4.1 и pahole 1.32. Переменные `HOSTCFLAGS`, `HOSTLDFLAGS` и `PKG_CONFIG_PATH` могут потребоваться, если средства сборки находятся за пределами стандартных путей. На компьютере с Nix готовый локальный набор на этом стенде подключается через `source build/linux74/env.sh` после `source build/local-env.sh`. Эти два файла локальны для рабочей машины.

Входы можно скачать в новый каталог. Уже имеющиеся файлы используйте повторно.

```sh
mkdir -p build/kernel-inputs
cd build/kernel-inputs
curl -fLSsO https://cdn.kernel.org/pub/linux/kernel/v7.x/linux-7.4.tar.xz
rev=f5b7a927c5778deb3b80e6b26ffeab937849d4c5
for part in base cfs eevdf-additions
do
    curl -fLSsO "https://raw.githubusercontent.com/Frogging-Family/linux-tkg/$rev/linux-tkg-patches/7.4/0003-glitched-$part.patch"
done
cd ../..
```

Сборщик проверяет SHA-256 всех четырёх входов до распаковки. Требуется новый выходной каталог. Все файлы для обеих сборок сохраняются в нём. Команд установки в систему нет.

```sh
nice -n 16 ionice -c 3 python3 kernel/build.py build/kernel-inputs build/kernels --jobs 3
```

В каждом будущем профиле нужно указывать соответствующие ядро и каталог модулей. Для эксперимента требуется активный набор переменных [сборщика](../README.md), включая Wayland, средства для BPF и архивы пакетов. Сценарий ниже выполняют из того же каталога проекта в обычной среде сборки образов.

```sh
for variant in plain tkg
do
    dir="$PWD/build/kernels/$variant"
    export KERNEL="$dir/bzImage" MODULES="$dir/modules"
    python3 tools/image.py configs/console/ninit.nith "$dir/ninit"
    python3 tools/image.py configs/console/iwc.nith "$dir/iwc"
    python3 tests/boot.py "$dir/ninit"
    python3 tests/audio.py "$dir/ninit"
    python3 tests/scheduler.py --classes "$dir/ninit"
done
python3 bench/compare.py build/kernels build/comparison.json --rounds 8
```

Сценарии запускают KVM без системных дисков. Тест загрузки подключает изолированный сетевой адаптер для DHCP. Все эксперименты с планировщиком и звуком выполняются без сети.
