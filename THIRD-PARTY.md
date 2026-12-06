# Third-party components

The diagnostic APK includes the following components. The build script verifies the downloaded files by SHA-256.

- [Vosk Android 0.3.75](https://github.com/alphacep/vosk-api) and [Vosk small US English 0.15](https://alphacephei.com/vosk/models), from Alpha Cephei. The model archive includes the upstream README.
- [Vosk example audio](https://github.com/alphacep/vosk-api/blob/master/python/example/test.wav). The fixed digit clip uses the first 3.5 seconds as mono PCM16.
- [Java Native Access 5.18.1](https://github.com/java-native-access/jna). The APK includes its license notice as `assets/JNA-LICENSE.txt`.

See the [Apache 2.0 license text](windows-dev/final-project/scripts/THIRD-PARTY-APACHE-2.0.txt) and [build inputs](windows-dev/final-project/scripts/build_probe.py).

## Windows speech recognition

The Windows launcher reuses the small English model from the APK. On first use it obtains Alpha Cephei's original `vosk-0.3.45-py3-none-win_amd64.whl` from PyPI and verifies SHA-256 `6994ddc68556c7e5730c3b6f6bad13320e3519b13ce3ed2aa25a86724e7c10ac`. Later runs can reuse the verified wheel offline. The public team kit distributes the download script. The larger English lgraph model is a separate optional benchmark download. [Vosk package and author](https://pypi.org/project/vosk/0.3.45/) · [Windows benchmark downloads](windows-tests/compare_asr_models.py)

The upstream Windows wheel includes `libvosk.dll`, the GCC runtimes `libgcc_s_seh-1.dll` and `libstdc++-6.dll`, and MinGW-w64 `libwinpthread-1.dll`. The Vosk source is licensed under Apache 2.0. The GCC libraries carry GPLv3 with the GCC Runtime Library Exception. MinGW-w64 publishes component-specific notices for winpthreads. [Vosk license](https://github.com/alphacep/vosk-api/blob/master/COPYING) · [GCC runtime licensing](https://gcc.gnu.org/onlinedocs/libstdc++/manual/license.html) · [Winpthreads license listing](https://packages.msys2.org/base/mingw-w64-winpthreads)

The native Vosk library in that wheel also includes OpenBLAS, distributed under the three-clause BSD license. [OpenBLAS project and license](https://github.com/OpenMathLib/OpenBLAS)

The optional Whisper installer obtains faster-whisper 1.2.1 and SYSTRAN's MIT-licensed conversion of OpenAI's English Whisper small weights. It verifies the fixed model revision and its weight checksum. On compatible NVIDIA systems it can also retrieve NVIDIA's CUDA 12 and cuDNN 9 libraries from PyPI into the demo's virtual environment. [faster-whisper package](https://pypi.org/project/faster-whisper/1.2.1/) · [Model and license](https://huggingface.co/Systran/faster-whisper-small.en/tree/d1d751a5f8271d482d14ca55d9e2deeebbae577f) · [NVIDIA Windows installation notes](https://docs.nvidia.com/cudnn/latest/installation/backend/windows/)
