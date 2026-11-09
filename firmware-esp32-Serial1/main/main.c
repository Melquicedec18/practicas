#include <stdio.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "driver/uart.h"
#include "esp_timer.h"
#include "esp_random.h" // Generador aleatorio por hardware del ESP32

#define UART_PORT_NUM      UART_NUM_0
#define UART_BAUD_RATE     115200

// Constantes de Framing
#define PKT_START_BYTE     0x7E
#define PKT_END_BYTE       0x7F
#define PKT_ESC_BYTE       0x7D
#define PKT_XOR_BYTE       0x20

#pragma pack(push, 1)
typedef struct {
    uint8_t  direccion_nodo[6];
    uint8_t  nivel;
    uint64_t etiqueta_tiempo;
    uint32_t num_secuencia;
    uint8_t  distancias[32];
    uint8_t  imu[34];
    float    temperatura;
    float    hum_ambiental;
    float    hum_suelo;
} PaqueteSensores_t;
#pragma pack(pop)

// Función auxiliar para generar un float aleatorio en un rango específico
float float_rand_rango(float min, float max) {
    // esp_random() devuelve un uint32_t (0 a 4294967295)
    return min + ((float)esp_random() / (float)UINT32_MAX) * (max - min);
}

size_t uart_frame_encode(uint8_t *dst, size_t dst_size, const uint8_t *src, size_t src_len) {
    size_t out_len = 0;
    if (dst_size < 2) return 0;
    
    dst[out_len++] = PKT_START_BYTE; 
    for (size_t i = 0; i < src_len; i++) {
        uint8_t byte = src[i];
        if (byte == PKT_START_BYTE || byte == PKT_END_BYTE || byte == PKT_ESC_BYTE) {
            dst[out_len++] = PKT_ESC_BYTE;
            dst[out_len++] = byte ^ PKT_XOR_BYTE;
        } else {
            dst[out_len++] = byte;
        }
    }
    dst[out_len++] = PKT_END_BYTE; 
    return out_len;
}

void tx_uart_task(void *arg) {
    PaqueteSensores_t paquete = {0};
    uint8_t tx_buffer[256]; 
    uint32_t contador = 0;

    // MAC estática para identificar este nodo en tu red
    uint8_t mac[6] = {0x12, 0x34, 0x56, 0x78, 0x9A, 0xBC};
    memcpy(paquete.direccion_nodo, mac, 6);

    while (1) {
        paquete.etiqueta_tiempo = esp_timer_get_time();
        paquete.num_secuencia = contador++;
        
        // Simular variaciones de sensores dentro de rangos realistas
        paquete.nivel = (esp_random() % 5) + 1;                 // Nivel aleatorio entre 1 y 5
        paquete.temperatura = float_rand_rango(20.0f, 35.0f);   // Entre 20.0 y 35.0 °C
        paquete.hum_ambiental = float_rand_rango(30.0f, 65.0f); // Entre 30.0 y 65.0 %
        paquete.hum_suelo = float_rand_rango(40.0f, 85.0f);     // Entre 40.0 y 85.0 %

        memset(paquete.distancias, 0xAA, 32);
        memset(paquete.imu, 0xBB, 34); 

        size_t enc_len = uart_frame_encode(tx_buffer, sizeof(tx_buffer), (uint8_t *)&paquete, sizeof(paquete));
        if (enc_len > 0) {
            uart_write_bytes(UART_PORT_NUM, tx_buffer, enc_len);
        }

        // pdMS_TO_TICKS(1000) = 1 segundo real en FreeRTOS
        vTaskDelay(pdMS_TO_TICKS(1000)); 
    }
}

void app_main(void) {
    uart_config_t uart_config = {
        .baud_rate = UART_BAUD_RATE,
        .data_bits = UART_DATA_8_BITS,
        .parity    = UART_PARITY_DISABLE,
        .stop_bits = UART_STOP_BITS_1,
        .flow_ctrl = UART_HW_FLOWCTRL_DISABLE,
    };
    uart_driver_install(UART_PORT_NUM, 512, 512, 0, NULL, 0);
    uart_param_config(UART_PORT_NUM, &uart_config);
    uart_set_pin(UART_PORT_NUM, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE);

    xTaskCreate(tx_uart_task, "tx_task", 4096, NULL, 5, NULL);
}