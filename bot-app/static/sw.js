// Service worker do Vempra: torna o painel e a página de agendamento instaláveis e mostra
// uma página amigável quando não há internet. Não guarda páginas em cache: agenda, dados de
// clientes e telas com login sempre vêm do servidor.
const CACHE = "vempra-v3";
const ARQUIVOS = ["/offline", "/static/vempra.css", "/static/publico.css", "/static/publico.js", "/static/favicon.svg", "/static/icone-192.png"];

self.addEventListener("install", (evento) => {
  evento.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(ARQUIVOS)));
  self.skipWaiting();
});

self.addEventListener("activate", (evento) => {
  evento.waitUntil(
    caches
      .keys()
      .then((nomes) => Promise.all(nomes.filter((nome) => nome !== CACHE).map((nome) => caches.delete(nome))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (evento) => {
  const pedido = evento.request;
  if (pedido.method !== "GET") return;
  if (pedido.mode === "navigate") {
    evento.respondWith(fetch(pedido).catch(() => caches.match("/offline")));
    return;
  }
  // Rede primeiro: uma versão nova do CSS chega a quem já instalou; o cache só cobre a falta de internet.
  const url = new URL(pedido.url);
  if (url.origin === self.location.origin && ARQUIVOS.includes(url.pathname)) {
    evento.respondWith(fetch(pedido).catch(() => caches.match(pedido)));
  }
});
