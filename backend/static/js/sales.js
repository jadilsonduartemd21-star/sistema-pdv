document.addEventListener("DOMContentLoaded", () => {
  const dataNode = document.getElementById("sales-products-data");
  const cartInput = document.getElementById("cart-json");
  const cartItemsNode = document.getElementById("cart-items");
  const totalNode = document.getElementById("cart-total");
  const costNode = document.getElementById("cart-cost");
  const profitNode = document.getElementById("cart-profit");
  const searchInput = document.getElementById("sales-search");
  const form = document.getElementById("sales-form");

  if (!dataNode || !cartInput || !cartItemsNode || !form) {
    return;
  }

  const products = JSON.parse(dataNode.textContent || "[]");
  const productMap = new Map(products.map((product) => [String(product.id), product]));
  const cart = new Map();

  const formatMoney = (cents) => `R$ ${(cents / 100).toFixed(2).replace(".", ",")}`;

  const syncButtons = () => {
    document.querySelectorAll("[data-add-product]").forEach((button) => {
      const productId = button.dataset.productId;
      const product = productMap.get(productId);
      const quantity = cart.get(productId)?.quantity || 0;
      button.disabled = quantity >= product.stock_quantity;
    });
  };

  const renderCart = () => {
    const rows = Array.from(cart.values());
    cartInput.value = JSON.stringify(rows.map((row) => ({ product_id: row.product_id, quantity: row.quantity })));

    if (!rows.length) {
      cartItemsNode.innerHTML = '<p class="empty-state">Adicione produtos para montar a venda.</p>';
      totalNode.textContent = "R$ 0,00";
      costNode.textContent = "R$ 0,00";
      profitNode.textContent = "R$ 0,00";
      syncButtons();
      return;
    }

    let total = 0;
    let cost = 0;

    cartItemsNode.innerHTML = rows
      .map((row) => {
        const subtotal = row.quantity * row.price_cents;
        const itemCost = row.quantity * row.cost_cents;
        total += subtotal;
        cost += itemCost;

        return `
          <div class="cart-row">
            <div>
              <strong>${row.name} ${row.size || ""}</strong>
              <p>${row.sku} - ${row.collection_name || "Sem colecao"}</p>
              <p>${formatMoney(subtotal)}</p>
            </div>
            <div class="cart-row-actions">
              <button class="cart-mini-btn" type="button" data-dec="${row.product_id}">-</button>
              <span>${row.quantity}</span>
              <button class="cart-mini-btn" type="button" data-inc="${row.product_id}">+</button>
              <button class="cart-mini-btn" type="button" data-remove="${row.product_id}">x</button>
            </div>
          </div>
        `;
      })
      .join("");

    totalNode.textContent = formatMoney(total);
    costNode.textContent = formatMoney(cost);
    profitNode.textContent = formatMoney(total - cost);
    syncButtons();
  };

  document.addEventListener("click", (event) => {
    const addButton = event.target.closest("[data-add-product]");
    if (addButton) {
      const productId = addButton.dataset.productId;
      const product = productMap.get(productId);
      const current = cart.get(productId);
      const nextQuantity = (current?.quantity || 0) + 1;

      if (nextQuantity > product.stock_quantity) {
        return;
      }

      cart.set(productId, {
        product_id: product.id,
        quantity: nextQuantity,
        name: product.name,
        sku: product.sku,
        size: product.size,
        collection_name: product.collection_name,
        price_cents: product.price_cents,
        cost_cents: product.cost_cents,
      });
      renderCart();
      return;
    }

    const incButton = event.target.closest("[data-inc]");
    if (incButton) {
      const productId = incButton.dataset.inc;
      const product = productMap.get(productId);
      const row = cart.get(productId);
      if (row && row.quantity < product.stock_quantity) {
        row.quantity += 1;
        renderCart();
      }
      return;
    }

    const decButton = event.target.closest("[data-dec]");
    if (decButton) {
      const productId = decButton.dataset.dec;
      const row = cart.get(productId);
      if (!row) {
        return;
      }
      row.quantity -= 1;
      if (row.quantity <= 0) {
        cart.delete(productId);
      }
      renderCart();
      return;
    }

    const removeButton = event.target.closest("[data-remove]");
    if (removeButton) {
      cart.delete(removeButton.dataset.remove);
      renderCart();
    }
  });

  if (searchInput) {
    searchInput.addEventListener("input", () => {
      const query = searchInput.value.trim().toLowerCase();
      document.querySelectorAll("[data-sales-product]").forEach((card) => {
        const haystack = card.dataset.search || "";
        card.style.display = !query || haystack.includes(query) ? "" : "none";
      });
    });
  }

  form.addEventListener("submit", (event) => {
    if (!cart.size) {
      event.preventDefault();
      window.alert("Adicione ao menos um produto ao carrinho.");
    }
  });

  renderCart();
});
