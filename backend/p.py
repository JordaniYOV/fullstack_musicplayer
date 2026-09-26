def absorption_coefficient(I0, I1, I2):
    k1 = 1 - (2 * I1 / I0)
    k2 = 1 - (I2 / I1)

    k_avg = (k1 + k2) / 2

    return k1, k2, k_avg


I0 = 15.3  # сюда значение I0
I1 = 6  # сюда значение I1
I2 = 6  # сюда значение I2

k1, k2, k_avg = absorption_coefficient(I0, I1, I2)

print(f"k по формуле (4): {k1:.4f}")
print(f"k по формуле (5): {k2:.4f}")
print(f"Среднее k: {k_avg:.4f}")