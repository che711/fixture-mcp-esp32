#include "rpc_server.h"

#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lwip/sockets.h"
#include "rpc.h"
#include "safety.h"
#include "sdkconfig.h"

static const char *TAG = "server";

#define LINE_MAX_BYTES 4096
#define POLL_MS        1000

static bool send_all(int sock, const char *data, size_t len)
{
    while (len > 0) {
        int n = send(sock, data, len, 0);
        if (n < 0) {
            if (errno == EINTR) {
                continue;
            }
            return false;
        }
        data += n;
        len -= n;
    }
    return true;
}

static bool send_line(int sock, char *msg)
{
    if (!msg) {
        return false;
    }
    bool ok = send_all(sock, msg, strlen(msg)) && send_all(sock, "\n", 1);
    cJSON_free(msg);
    return ok;
}

static void configure_client(int sock)
{
    int one = 1;
    int idle = 5, intvl = 2, cnt = 3; /* dead peer noticed in ~11 s */
    setsockopt(sock, SOL_SOCKET, SO_KEEPALIVE, &one, sizeof(one));
    setsockopt(sock, IPPROTO_TCP, TCP_KEEPIDLE, &idle, sizeof(idle));
    setsockopt(sock, IPPROTO_TCP, TCP_KEEPINTVL, &intvl, sizeof(intvl));
    setsockopt(sock, IPPROTO_TCP, TCP_KEEPCNT, &cnt, sizeof(cnt));
    setsockopt(sock, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
}

static void reject_busy(int listen_sock)
{
    int s = accept(listen_sock, NULL, NULL);
    if (s >= 0) {
        send_line(s, rpc_error_response(RPC_ERR_NO_SESSION, "fixture is busy with another client"));
        close(s);
        ESP_LOGW(TAG, "rejected a second client");
    }
}

static void end_session(rpc_session_t *session, const char *reason)
{
    if (session->open) {
        session->open = false;
        safety_rollback(reason);
    }
}

/* Serves one client until it disconnects or times out. */
static void serve_client(int listen_sock, int sock)
{
    rpc_session_t session = {0};
    char *buf = malloc(LINE_MAX_BYTES);
    size_t used = 0;
    int64_t last_activity = esp_timer_get_time();
    const char *reason = "connection closed";

    if (!buf) {
        ESP_LOGE(TAG, "out of memory");
        return;
    }

    for (;;) {
        fd_set rfds;
        FD_ZERO(&rfds);
        FD_SET(sock, &rfds);
        FD_SET(listen_sock, &rfds);
        struct timeval tv = {.tv_sec = POLL_MS / 1000, .tv_usec = (POLL_MS % 1000) * 1000};
        int maxfd = sock > listen_sock ? sock : listen_sock;
        int r = select(maxfd + 1, &rfds, NULL, NULL, &tv);
        if (r < 0 && errno != EINTR) {
            reason = "select error";
            break;
        }

        int64_t now = esp_timer_get_time();
        if (now - last_activity > (int64_t)CONFIG_FIXTURE_IDLE_TIMEOUT_S * 1000000) {
            reason = "idle timeout";
            break;
        }
        if (session.open && now - session.opened_us > (int64_t)CONFIG_FIXTURE_RUN_TIMEOUT_S * 1000000) {
            send_line(sock, rpc_error_response(RPC_ERR_TIMEOUT, "run timeout, state rolled back"));
            reason = "run timeout";
            break;
        }
        if (r <= 0) {
            continue;
        }
        if (FD_ISSET(listen_sock, &rfds)) {
            reject_busy(listen_sock);
        }
        if (!FD_ISSET(sock, &rfds)) {
            continue;
        }

        int n = recv(sock, buf + used, LINE_MAX_BYTES - used, 0);
        if (n <= 0) {
            reason = n == 0 ? "connection closed" : "connection lost";
            break;
        }
        used += n;
        last_activity = now;

        /* Handle every complete line in the buffer. */
        char *start = buf;
        char *nl;
        bool failed = false;
        while ((nl = memchr(start, '\n', used - (start - buf))) != NULL) {
            size_t len = nl - start;
            if (len > 0 && start[len - 1] == '\r') {
                len--;
            }
            if (len > 0 && !send_line(sock, rpc_handle_line(start, len, &session))) {
                failed = true;
                break;
            }
            start = nl + 1;
        }
        if (failed) {
            reason = "send failed";
            break;
        }
        used -= start - buf;
        memmove(buf, start, used);

        if (used == LINE_MAX_BYTES) {
            send_line(sock, rpc_error_response(RPC_ERR_INVALID_REQUEST, "request line too long"));
            reason = "request line too long";
            break;
        }
    }

    free(buf);
    ESP_LOGI(TAG, "client disconnected: %s", reason);
    end_session(&session, reason);
}

static void server_task(void *arg)
{
    for (;;) {
        int listen_sock = socket(AF_INET, SOCK_STREAM, IPPROTO_IP);
        if (listen_sock < 0) {
            ESP_LOGE(TAG, "socket: errno %d", errno);
            vTaskDelay(pdMS_TO_TICKS(1000));
            continue;
        }
        int one = 1;
        setsockopt(listen_sock, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));

        struct sockaddr_in addr = {
            .sin_family = AF_INET,
            .sin_port = htons(CONFIG_FIXTURE_TCP_PORT),
            .sin_addr.s_addr = htonl(INADDR_ANY),
        };
        if (bind(listen_sock, (struct sockaddr *)&addr, sizeof(addr)) != 0 || listen(listen_sock, 1) != 0) {
            ESP_LOGE(TAG, "bind/listen: errno %d", errno);
            close(listen_sock);
            vTaskDelay(pdMS_TO_TICKS(1000));
            continue;
        }
        ESP_LOGI(TAG, "listening on TCP port %d", CONFIG_FIXTURE_TCP_PORT);

        for (;;) {
            struct sockaddr_in peer;
            socklen_t peer_len = sizeof(peer);
            int sock = accept(listen_sock, (struct sockaddr *)&peer, &peer_len);
            if (sock < 0) {
                ESP_LOGE(TAG, "accept: errno %d", errno);
                break;
            }
            char ip[16];
            inet_ntoa_r(peer.sin_addr, ip, sizeof(ip));
            ESP_LOGI(TAG, "client connected: %s", ip);
            configure_client(sock);
            serve_client(listen_sock, sock);
            shutdown(sock, SHUT_RDWR);
            close(sock);
        }
        close(listen_sock);
    }
}

esp_err_t rpc_server_start(void)
{
    BaseType_t ok = xTaskCreate(server_task, "rpc_server", 8192, NULL, 5, NULL);
    return ok == pdPASS ? ESP_OK : ESP_ERR_NO_MEM;
}
