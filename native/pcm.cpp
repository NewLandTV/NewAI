#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>

#ifdef _WIN32
#define NEWAI_EXPORT extern "C" __declspec(dllexport)
#else
#define NEWAI_EXPORT extern "C" __attribute__((visibility("default")))
#endif

NEWAI_EXPORT int newai_pcm_version() { return 1; }

// Finite float32 mono at 24 kHz -> 48 kHz signed little-endian stereo.
NEWAI_EXPORT int newai_stereo(const float* in, std::size_t n, std::uint8_t* out, std::size_t capacity) {
    if (n > capacity / 8 || (!in && n) || (!out && n)) return 0;
    auto sample = [](float value, std::uint8_t* dest) {
        const auto s = static_cast<std::uint16_t>(static_cast<int>(std::clamp(value * 32767.f, -32768.f, 32767.f)));
        dest[0] = dest[2] = static_cast<std::uint8_t>(s);
        dest[1] = dest[3] = static_cast<std::uint8_t>(s >> 8);
    };
    for (std::size_t i = 0; i < n; ++i) {
        if (!std::isfinite(in[i])) return 0;
        const float next = i + 1 < n ? in[i + 1] : in[i];
        if (!std::isfinite(next)) return 0;
        sample(in[i], out + 8*i);
        sample(i + 1 < n ? (in[i] + next) * .5f : in[i], out + 8*i + 4);
    }
    return 1;
}

NEWAI_EXPORT int newai_levels(const std::uint8_t* in, std::size_t bytes, std::size_t window,
                              double* out, std::size_t capacity) {
    if (window == 0 || (!in && bytes)) return 0;
    const auto samples = (bytes / 4) * 2;
    if (samples / window + (samples % window != 0) > capacity || (!out && samples)) return 0;
    std::size_t offset = 0, index = 0;
    while (offset < samples) {
        const auto count = std::min(window, samples - offset);
        double sum = 0;
        for (std::size_t i = 0; i < count; ++i, ++offset) {
            const auto code = in[2*offset] | (in[2*offset + 1] << 8);
            const int s = code >= 32768 ? code - 65536 : code;
            sum += s * s;
        }
        out[index++] = std::clamp((std::sqrt(sum / static_cast<double>(count)) - 150.) / 5100., 0., 1.);
    }
    return 1;
}
