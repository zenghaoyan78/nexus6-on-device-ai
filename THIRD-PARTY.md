# Third-party components

The diagnostic APK includes the following components. The build script verifies the downloaded files by SHA-256.

- [Vosk Android 0.3.75](https://github.com/alphacep/vosk-api) and [Vosk small US English 0.15](https://alphacephei.com/vosk/models), from Alpha Cephei. The model archive includes the upstream README.
- [Vosk example audio](https://github.com/alphacep/vosk-api/blob/master/python/example/test.wav). The fixed digit clip uses the first 3.5 seconds as mono PCM16.
- [Java Native Access 5.18.1](https://github.com/java-native-access/jna). The APK includes its license notice as `assets/JNA-LICENSE.txt`.

See the [Apache 2.0 license text](windows-dev/final-project/scripts/THIRD-PARTY-APACHE-2.0.txt) and [build inputs](windows-dev/final-project/scripts/build_probe.py). For optional desktop comparisons, the [Windows script](windows-tests/compare_asr_models.py) retrieves the Vosk Windows runtime and the larger lgraph model separately.
