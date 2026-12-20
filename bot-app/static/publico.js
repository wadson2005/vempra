// Melhorias das páginas públicas. Tudo funciona sem este arquivo; ele só refina a experiência.
(function () {
  "use strict";

  // No celular os dias rolam de lado: centraliza o dia escolhido sem mexer na rolagem da página.
  function centralizarDiaEscolhido() {
    var faixa = document.querySelector(".vp-dias-lista");
    var atual = faixa && faixa.querySelector('[aria-current="true"]');
    if (!atual || faixa.scrollWidth <= faixa.clientWidth) return;
    var item = atual.parentElement;
    faixa.scrollLeft = item.offsetLeft - faixa.clientWidth / 2 + item.offsetWidth / 2;
  }

  // Botão de envio que continua focável enquanto envia (o foco não se perde), troca o texto para o
  // leitor de tela anunciar o progresso e impede o segundo toque.
  function protegerEnvios() {
    document.querySelectorAll("form[data-enviando-texto]").forEach(function (form) {
      form.addEventListener("submit", function (evento) {
        var botao = form.querySelector('button[type="submit"]');
        if (!botao) return;
        if (botao.getAttribute("aria-disabled") === "true") {
          evento.preventDefault();
          return;
        }
        botao.dataset.textoOriginal = botao.textContent;
        botao.setAttribute("aria-disabled", "true");
        botao.classList.add("vp-enviando");
        botao.textContent = form.getAttribute("data-enviando-texto");
      });
    });
  }

  // Ao voltar pelo botão do navegador, a página sai do cache com o botão ainda "enviando".
  window.addEventListener("pageshow", function (evento) {
    if (!evento.persisted) return;
    document.querySelectorAll("button.vp-enviando").forEach(function (botao) {
      botao.removeAttribute("aria-disabled");
      botao.classList.remove("vp-enviando");
      if (botao.dataset.textoOriginal) botao.textContent = botao.dataset.textoOriginal;
    });
  });

  function iniciar() {
    centralizarDiaEscolhido();
    protegerEnvios();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", iniciar);
  } else {
    iniciar();
  }
})();
