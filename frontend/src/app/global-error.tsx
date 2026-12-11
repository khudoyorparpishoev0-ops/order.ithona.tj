"use client";

// Последний рубеж: срабатывает, когда не отрисовался даже корневой макет (переводы недоступны).
export default function GlobalError({ reset }: { reset: () => void }) {
  return (
    <html lang="ru">
      <body>
        <main role="alert">
          <p>IT-HONA FINANCE</p>
          <button type="button" onClick={reset}>↻</button>
        </main>
      </body>
    </html>
  );
}
