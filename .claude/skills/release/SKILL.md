---
name: release
description: Проверить ShiroCut и собрать подписанный APK. Используй, когда правки готовы и нужен новый APK, или когда просят прогнать тесты.
---

# Выпуск ShiroCut

1. Тесты: `python3 tools/check.py` (около 3 минут, запускай в фоне), во время работы хватает `python3 tools/check.py quick`. Печатает по строке на тест, полный вывод читать не нужно.
2. Подними `versionCode` (1.3.0 → 1030000) и `versionName` в `android/app/build.gradle.kts` и версию в первой строке `README.md`. Обнови `CLAUDE.md`, если изменилось поведение.
3. Ключ подписи: `android/shirocut.jks` и `android/keystore.properties`. Нет их — попроси у автора `ShiroCut-signing-key.zip` и не собирай с другим ключом: обновление не встанет. В Git не добавляй.
4. Сборка в облаке:

   ```bash
   cd android && LC_ALL=C.UTF-8 ANDROID_HOME=/opt/sdk ./gradlew --no-daemon -q -I tools/cloud.gradle assembleRelease lintRelease -PbuildPython=$(ls -d ~/.local/share/uv/python/cpython-3.14*/bin/python3.14 | tail -1)
   ```

5. Проверка: `/opt/sdk/build-tools/36.0.0/apksigner verify --print-certs <apk> | grep SHA-256` начинается с `248f885b`, версия видна в `aapt2 dump badging`.
6. Отдай автору файл `ShiroCut-<версия>.apk` и скажи, что на телефоне он не проверен. В `main` переноси только с разрешения автора.
