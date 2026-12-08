// A uni.request-compatible transport for the packaged Android WebView.
export function createAndroidRequest(http, inForeground) {
    return function request(options) {
        let finished = false
        const timer = setTimeout(fail, options.timeout)
        const task = {
            // CapacitorHttp exposes no native cancellation handle. Discard its late reply.
            abort() {
                finished = true
                clearTimeout(timer)
            },
        }
        function fail() {
            if (finished) return
            task.abort()
            options.fail()
        }
        async function send() {
            if (!inForeground()) return fail()
            const snapshot = options.method === 'GET'
            try {
                const response = await http.request({
                    url: options.url, method: options.method,
                    headers: snapshot ? options.header : { ...options.header, 'Content-Type': 'application/json' },
                    ...(snapshot ? {} : { data: options.data }),
                    responseType: snapshot ? 'arraybuffer' : 'json',
                    disableRedirects: true, connectTimeout: options.timeout, readTimeout: options.timeout,
                })
                if (finished) return
                if (!inForeground()) return fail()
                let data = response.data
                if (snapshot && response.status >= 200 && response.status < 300) {
                    // Android's text reader removes the final SSE newline. Binary mode returns Base64.
                    const bytes = Uint8Array.from(atob(data), char => char.charCodeAt(0))
                    data = new TextDecoder('utf-8', { fatal: true }).decode(bytes)
                }
                task.abort()
                options.success({ statusCode: response.status, data })
            } catch {
                fail()
            }
        }
        send()
        return task
    }
}
