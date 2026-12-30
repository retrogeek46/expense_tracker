window.ui = SwaggerUIBundle({
  url: "/openapi.json", dom_id: "#ui", validatorUrl: null,
  requestInterceptor: async (req) => {
    if (req.method && req.method !== "GET" && !req.headers["X-CSRF-Token"]) {
      const s = await fetch("/api/v1/session").then((r) => r.json());
      req.headers["X-CSRF-Token"] = s.csrf;
    }
    return req;
  },
});
