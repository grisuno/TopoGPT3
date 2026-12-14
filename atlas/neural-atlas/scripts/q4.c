// CPU reference, single token. Each row stores blocks of 64 affine 4-bit
// coefficients. Move the block scale and bias outside the inner dot product.
#include <stdint.h>
#include <string.h>

static float bf16(uint16_t x) {
    uint32_t bits = (uint32_t)x << 16;
    float f;
    memcpy(&f, &bits, sizeof(f));
    return f;
}

void matvec(const uint8_t *restrict w, const uint16_t *restrict scales,
            const uint16_t *restrict biases, const float *restrict x,
            int rows, int cols, float *restrict y) {
    float sums[128];  // 8,192 is the widest projection.
    int groups = cols / 64;
    for (int g = 0; g < groups; ++g) {
        float sum = 0;
        for (int i = 0; i < 64; ++i) sum += x[64*g+i];
        sums[g] = sum;
    }
    for (int r = 0; r < rows; ++r) {
        float value = 0;
        for (int g = 0; g < groups; ++g) {
            float dot = 0;
            const float *input = x + 64*g;
            for (int i = 0; i < 32; ++i) {
                dot += input[2*i]*(w[i] & 15) + input[2*i+1]*(w[i] >> 4);
            }
            value += dot * bf16(*scales++) + sums[g] * bf16(*biases++);
            w += 32;
        }
        y[r] = value;
    }
}
