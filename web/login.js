"use strict";

// Pagina di accesso dell'interfaccia web: il server imposta il cookie e la pagina torna all'app.
const loginForm = document.getElementById("login-form");
const loginError = document.getElementById("login-error");
const loginButton = document.getElementById("login-button");

loginForm.addEventListener("submit", async event => {
  event.preventDefault();
  loginError.hidden = true;
  loginButton.disabled = true;
  try {
    const response = await fetch("/api/login", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        username: document.getElementById("login-username").value,
        password: document.getElementById("login-password").value,
        remember: document.getElementById("login-remember").checked
      })
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || `Errore HTTP ${response.status}`);
    location.replace("/");
  } catch (error) {
    loginError.textContent = error.message === "Failed to fetch" ? "Server non raggiungibile." : error.message;
    loginError.hidden = false;
    document.getElementById("login-password").select();
  } finally {
    loginButton.disabled = false;
  }
});
