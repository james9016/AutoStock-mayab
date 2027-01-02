let VEHICULOS = {};
        let RANGOS_MODELOS = {};
        const PRODUCTOS_LISTA = JSON.parse(document.getElementById('data-productos')?.textContent || '[]');
        const PRODUCTOS_MAP = Object.fromEntries(PRODUCTOS_LISTA.map(p => [String(p.id), p]));
        const ANUNCIOS_LISTA = JSON.parse(document.getElementById('data-anuncios')?.textContent || '[]');
        const ANUNCIOS_MAP = Object.fromEntries(ANUNCIOS_LISTA.map(a => [String(a.id), a]));

        const CSRF_TOKEN = window.AUTOSTOCK_CONFIG.CSRF_TOKEN;
        const USUARIO_ID = window.AUTOSTOCK_CONFIG.USUARIO_ID;
        const ROL_USUARIO = window.AUTOSTOCK_CONFIG.ROL_USUARIO;
        const ES_ADMIN = window.AUTOSTOCK_CONFIG.ES_ADMIN;
        const ES_OPERADOR = window.AUTOSTOCK_CONFIG.ES_OPERADOR;
        const ES_MECANICO = window.AUTOSTOCK_CONFIG.ES_MECANICO;
        const WHATSAPP_MOSTRADOR = window.AUTOSTOCK_CONFIG.WHATSAPP_MOSTRADOR;
        const STRIKES_USUARIO = window.AUTOSTOCK_CONFIG.STRIKES_USUARIO;
        const NOMBRE_TALLER = window.AUTOSTOCK_CONFIG.NOMBRE_TALLER;
        // Precio que ve el cliente final (Modo Cliente y cotizaciones).
        const precioCliente = (p) => Number(p.precio_publico_original || p.precio_sugerido || 0);


        // --- BARRA DE PROGRESO SUPERIOR Y SPINNERS ANTI-DOBLE CLIC ---
        let timerProgreso = null;
        function iniciarCargaGlobal() {
            const bar = document.getElementById('top-progress-bar');
            if (!bar) return;
            clearInterval(timerProgreso);
            bar.style.opacity = '1';
            bar.style.width = '18%';
            let avance = 18;
            timerProgreso = setInterval(() => {
                if (avance < 92) {
                    avance += (92 - avance) * 0.14;
                    bar.style.width = `${avance.toFixed(1)}%`;
                }
            }, 220);
        }


        function activarSpinnersFormularios() {
            document.querySelectorAll('form.form-con-carga').forEach(form => {
                form.addEventListener('submit', function(e) {
                    if (e.defaultPrevented) return;
                    const btn = form.querySelector('button[type="submit"]');
                    if (btn && !btn.disabled) {
                        btn.disabled = true;
                        btn.classList.add('opacity-75', 'cursor-not-allowed');
                        btn.innerHTML = `<span class="spinner-ring mr-1.5"></span><span>Procesando...</span>`;
                    }
                    iniciarCargaGlobal();
                });
            });
        }

        // --- TOAST FLOTANTE SUAVE ---
        function mostrarToast(mensaje, tipo = 'ok') {
            const prev = document.getElementById('toast-autostock');
            if (prev) prev.remove();
            const el = document.createElement('div');
            el.id = 'toast-autostock';
            const borde = tipo === 'err' ? 'border-red-500 text-red-200' : 'border-orange-500 text-white';
            el.className = `fixed bottom-20 left-1/2 -translate-x-1/2 bg-slate-900 ${borde} text-xs font-extrabold px-4 py-2.5 rounded-full shadow-xl z-50 border transition-opacity duration-200`;
            el.textContent = mensaje;
            document.body.appendChild(el);
            setTimeout(() => { el.style.opacity = '0'; setTimeout(() => el.remove(), 220); }, 2200);
        }

        function limpiarQueryURL() {
            const url = new URL(window.location.href);
            url.searchParams.delete('msg');
            url.searchParams.delete('error');
            window.history.replaceState({}, '', url.toString());
        }

        // --- OJITO DE CONTRASEÑA CON AUTO-OCULTADO DE 4 SEGUNDOS ---
        const timersClave = {};
        function toggleVisibilidadClave(inputId, btn) {
            const input = document.getElementById(inputId);
            if (!input) return;
            clearTimeout(timersClave[inputId]);

            if (input.type === 'password') {
                input.type = 'text';
                btn.innerHTML = '<i data-lucide="eye" class="w-4 h-4 text-orange-500"></i>';
                if (window.lucide) lucide.createIcons();
                timersClave[inputId] = setTimeout(() => {
                    input.type = 'password';
                    btn.innerHTML = '<i data-lucide="eye-off" class="w-4 h-4"></i>';
                    if (window.lucide) lucide.createIcons();
                }, 4000);
            } else {
                input.type = 'password';
                btn.innerHTML = '<i data-lucide="eye-off" class="w-4 h-4"></i>';
                if (window.lucide) lucide.createIcons();
            }
        }

        function ocultarTodasLasClaves() {
            Object.keys(timersClave).forEach(id => clearTimeout(timersClave[id]));
            document.querySelectorAll('.input-clave-segura').forEach(inp => inp.type = 'password');
        }
             // --- PILA DE MODALES Y NAVEGACIÓN INTELIGENTE (BOTÓN ATRÁS ANDROID) ---
        let pilaModales = [];
        let vistaActual = 'inicio';
        let ultimoToqueAtras = 0;

        function abrirModalPorId(idModal) {
            const modal = document.getElementById(idModal);
            if (!modal) return;
            modal.classList.remove('hidden');
            if (!pilaModales.includes(idModal)) {
                pilaModales.push(idModal);
                window.history.pushState({ tipo: 'modal', id: idModal }, '', window.location.href);
            }
            if (idModal === 'modal-mi-inventario') filtrarModalInventario();
            if (window.lucide) lucide.createIcons();
        }

        function cerrarModalActivo(desdePopstate = false) {
            if (!pilaModales.length) return false;
            const idCerrar = pilaModales.pop();
            if (idCerrar === 'menu-lateral') {
                const panel = document.getElementById('panel-lateral');
                if (panel) panel.classList.add('translate-x-full');
                setTimeout(() => document.getElementById('menu-lateral')?.classList.add('hidden'), 180);
            } else {
                document.getElementById(idCerrar)?.classList.add('hidden');
            }
            if (idCerrar === 'modal-lightbox') resetZoomLightbox();
            return true;
        }

        function toggleMenuLateral() {
            const menu = document.getElementById('menu-lateral');
            const panel = document.getElementById('panel-lateral');
            if (!menu || !panel) return;
            if (menu.classList.contains('hidden')) {
                menu.classList.remove('hidden');
                if (!pilaModales.includes('menu-lateral')) {
                    pilaModales.push('menu-lateral');
                    window.history.pushState({ tipo: 'modal', id: 'menu-lateral' }, '', window.location.href);
                }
                setTimeout(() => panel.classList.remove('translate-x-full'), 10);
            } else {
                cerrarModalActivo();
            }
        }

        function cambiarVista(vista, desdePopstate = false) {
            while (pilaModales.length) cerrarModalActivo(true);
            vistaActual = vista;
            if (vista === 'mercado' && USUARIO_ID) cargarBandejaMercado();
            document.body.classList.toggle('modo-suite', vista === 'suite');
            document.querySelectorAll('.vista-seccion').forEach(el => el.classList.add('hidden'));
            const destino = document.getElementById('vista-' + vista);
            if (destino) destino.classList.remove('hidden');

            document.querySelectorAll('.nav-btn').forEach(btn => {
                btn.classList.remove('text-orange-600', 'font-extrabold');
                btn.classList.add('text-slate-500', 'font-bold');
            });
            const navActivo = document.getElementById('nav-' + vista);
            if (navActivo) {
                navActivo.classList.remove('text-slate-500', 'font-bold');
                navActivo.classList.add('text-orange-600', 'font-extrabold');
            }

            document.querySelectorAll('.nav-desk-btn').forEach(btn => {
                btn.classList.remove('bg-orange-500', 'bg-blue-600', 'text-white', 'text-slate-950', 'font-extrabold');
                btn.classList.add('text-slate-300', 'font-bold');
            });
            const navDeskActivo = document.getElementById('nav-desk-' + vista);
            if (navDeskActivo) {
                navDeskActivo.classList.remove('text-slate-300', 'font-bold', 'text-amber-300', 'text-orange-300', 'text-blue-300');
                navDeskActivo.classList.add('bg-blue-600', 'text-white', 'font-extrabold');
            }

            if (vista === 'favoritos') renderizarFavoritos();
            if (vista === 'carrito') renderizarCarrito();
            if (vista === 'garaje') renderizarVistaGaraje();

            if (!desdePopstate && vista !== 'inicio') {
                window.history.pushState({ tipo: 'vista', vista }, '', window.location.href);
            }
            window.scrollTo({ top: 0, behavior: 'smooth' });
            if (window.lucide) lucide.createIcons();
        }

        // Control exacto del botón triangular Atrás en Android
        window.history.replaceState({ tipo: 'raiz' }, '', window.location.href);
        window.history.pushState({ tipo: 'ancla' }, '', window.location.href);

        window.addEventListener('popstate', function () {
            if (pilaModales.length > 0) {
                cerrarModalActivo(true);
                window.history.pushState({ tipo: 'ancla' }, '', window.location.href);
                return;
            }
            if (window.Boveda?.atras()) {
                window.history.pushState({ tipo: 'ancla' }, '', window.location.href);
                return;
            }
            if (vistaActual !== 'inicio') {
                cambiarVista('inicio', true);
                window.history.pushState({ tipo: 'ancla' }, '', window.location.href);
                return;
            }
            const ahora = Date.now();
            if (ahora - ultimoToqueAtras < 2500) {
                window.history.back();
            } else {
                ultimoToqueAtras = ahora;
                window.history.pushState({ tipo: 'ancla' }, '', window.location.href);
                mostrarToast('Presiona Atrás nuevamente para salir');
            }
        });

        // --- VISOR LIGHTBOX CON ZOOM Y DESLIZAMIENTO ---
        let fotosLightbox = [];
        let indiceLightbox = 0;
        let zoomActivo = false;

        function abrirLightbox(listaFotos, indiceInicial = 0) {
            if (!listaFotos || !listaFotos.length) return;
            fotosLightbox = listaFotos;
            indiceLightbox = indiceInicial;
            resetZoomLightbox();
            actualizarImagenLightbox();
            abrirModalPorId('modal-lightbox');
        }

        function actualizarImagenLightbox() {
            const img = document.getElementById('lightbox-img');
            const cont = document.getElementById('lightbox-contador');
            if (img) img.src = fotosLightbox[indiceLightbox];
            if (cont) cont.textContent = `${indiceLightbox + 1} / ${fotosLightbox.length}`;
        }

        function navegarLightbox(delta) {
            if (!fotosLightbox.length) return;
            resetZoomLightbox();
            indiceLightbox = (indiceLightbox + delta + fotosLightbox.length) % fotosLightbox.length;
            actualizarImagenLightbox();
        }

        function toggleZoomLightbox() {
            const img = document.getElementById('lightbox-img');
            const btn = document.getElementById('txt-zoom-lb');
            if (!img) return;
            zoomActivo = !zoomActivo;
            img.style.transform = zoomActivo ? 'scale(1.85)' : 'scale(1)';
            if (btn) btn.textContent = zoomActivo ? 'Alejar' : 'Zoom';
            document.getElementById('ico-zoom-in')?.classList.toggle('hidden', zoomActivo);
            document.getElementById('ico-zoom-out')?.classList.toggle('hidden', !zoomActivo);
        }

        function resetZoomLightbox() {
            zoomActivo = false;
            const img = document.getElementById('lightbox-img');
            const btn = document.getElementById('txt-zoom-lb');
            if (img) img.style.transform = 'scale(1)';
            if (btn) btn.textContent = 'Zoom';
            document.getElementById('ico-zoom-in')?.classList.remove('hidden');
            document.getElementById('ico-zoom-out')?.classList.add('hidden');
        }

        // --- VISTA CLIENTE BLINDADA CON PIN EN SERVIDOR ---
        const TIENE_PIN_CONFIGURADO = window.AUTOSTOCK_CONFIG.TIENE_PIN_CONFIGURADO;
        let modoClienteActivo = TIENE_PIN_CONFIGURADO && (localStorage.getItem('autostock_modo_cliente') === '1');

        let categoriaSeleccionada = '';

        function seleccionarCategoriaRapida(cat, btn) {
            categoriaSeleccionada = cat;
            document.querySelectorAll('.cat-pill').forEach(b => {
                b.classList.remove('bg-blue-600', 'text-white', 'font-extrabold');
                b.classList.add('bg-slate-100', 'text-slate-700', 'font-bold');
            });
            if (btn) {
                btn.classList.remove('bg-slate-100', 'text-slate-700', 'font-bold');
                btn.classList.add('bg-blue-600', 'text-white', 'font-extrabold');
            }
            filtrarProductos();
        }

        function toggleModoCliente() {
            if (!modoClienteActivo) {
                modoClienteActivo = true;
                localStorage.setItem('autostock_modo_cliente', '1');
                aplicarModoClienteVisual();
                mostrarToast('Vista Cliente activada (Márgenes ocultos)');
            } else if (!TIENE_PIN_CONFIGURADO) {
                modoClienteActivo = false;
                localStorage.removeItem('autostock_modo_cliente');
                aplicarModoClienteVisual();
                mostrarToast('Modo Taller activo. Configura tu PIN en Mi Taller.');
            } else {
                const inp = document.getElementById('input-pin-verificacion');
                if (inp) inp.value = '';
                abrirModalPorId('modal-pin-taller');
                setTimeout(() => inp?.focus(), 120);
            }
        }

        async function confirmarPinTaller() {
            const inp = document.getElementById('input-pin-verificacion');
            const btn = document.getElementById('btn-confirmar-pin');
            const pin = (inp?.value || '').trim();
            if (pin.length !== 4) {
                mostrarToast('Ingresa los 4 dígitos del PIN', 'err');
                return;
            }
            btn.disabled = true;
            btn.textContent = 'Verificando...';
            try {
                const resp = await fetch('/taller/verificar-pin', {
                    method: 'POST',
                    headers: { 'X-CSRF-Token': CSRF_TOKEN, 'Content-Type': 'application/json' },
                    body: JSON.stringify({ pin })
                });
                const data = await resp.json();
                if (data.ok) {
                    modoClienteActivo = false;
                    localStorage.setItem('autostock_modo_cliente', '0');
                    cerrarModalActivo();
                    aplicarModoClienteVisual();
                    mostrarToast('Vista Taller desbloqueada');
                } else {
                    inp.value = '';
                    inp.focus();
                    mostrarToast('PIN incorrecto', 'err');
                }
            } catch (_) {
                mostrarToast('Error de conexión al verificar PIN', 'err');
            } finally {
                btn.disabled = false;
                btn.textContent = 'Verificar PIN';
            }
        }

        function aplicarModoClienteVisual() {
            const btn = document.getElementById('btn-modo-cliente');
            const txt = document.getElementById('texto-modo-cliente');
            const btnCfg = document.getElementById('btn-menu-config-taller');
            if (btn && txt) {
                if (modoClienteActivo) {
                    btn.className = 'px-2.5 py-2 rounded-xl bg-amber-500/20 border border-amber-400 text-amber-300 text-xs font-extrabold flex items-center gap-1 transition';
                    txt.textContent = 'Cliente';
                    if (btnCfg) btnCfg.classList.add('hidden');
                } else {
                    btn.className = 'px-2.5 py-2 rounded-xl bg-emerald-600/20 border border-emerald-500/40 text-emerald-300 text-xs font-extrabold flex items-center gap-1 transition';
                    txt.textContent = 'Taller';
                    if (btnCfg) btnCfg.classList.remove('hidden');
                }
            }
            document.querySelectorAll('.etiqueta-precio-taller').forEach(el => {
                el.classList.toggle('hidden', modoClienteActivo);
            });
            document.querySelectorAll('.precio-dinamico').forEach(el => {
                const base = parseFloat(el.dataset.precioBase || '0');
                const mostrado = modoClienteActivo ? parseFloat(el.dataset.precioPublico || el.dataset.precioBase || '0') : base;
                el.textContent = `$${mostrado.toLocaleString('es-MX', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
            });
        }
            // --- DETALLE DE REFACCIÓN Y CONTROL TOTAL ADMIN ---
        let idPiezaAbiertaActual = null;

        function copiarEnlacePiezaActual() {
            if (!idPiezaAbiertaActual) return;
            const url = new URL(window.location.origin + window.location.pathname);
            url.searchParams.set('pieza', idPiezaAbiertaActual);
            navigator.clipboard.writeText(url.toString()).then(() => {
                mostrarToast('🔗 Enlace de refacción copiado');
            }).catch(() => {
                mostrarToast('No se pudo copiar el enlace', 'err');
            });
        }
        function moverCarrusel(carruselId, direccion) {
            const el = document.getElementById(carruselId);
            if (!el) return;
            const ancho = el.clientWidth || 300;
            const maxScroll = el.scrollWidth - ancho;
            if (direccion > 0 && el.scrollLeft >= maxScroll - 10) {
                el.scrollTo({ left: 0, behavior: 'smooth' });
            } else if (direccion < 0 && el.scrollLeft <= 10) {
                el.scrollTo({ left: maxScroll, behavior: 'smooth' });
            } else {
                el.scrollBy({ left: direccion * ancho, behavior: 'smooth' });
            }
        }

        function configurarCarruselInteractivo(carruselId, puntosId, prevBtnId, nextBtnId, totalFotos) {
            const carrusel = document.getElementById(carruselId);
            const puntos = document.getElementById(puntosId);
            const btnPrev = document.getElementById(prevBtnId);
            const btnNext = document.getElementById(nextBtnId);
            const hayVarias = totalFotos > 1;

            [btnPrev, btnNext].forEach(b => {
                if (!b) return;
                b.classList.toggle('hidden', !hayVarias);
                b.classList.toggle('flex', hayVarias);
            });

            if (!carrusel || !puntos || !hayVarias) return;
            const actualizarDots = () => {
                const ancho = carrusel.clientWidth || 1;
                const idx = Math.round(carrusel.scrollLeft / ancho);
                Array.from(puntos.children).forEach((dot, i) => {
                    dot.className = i === idx
                        ? 'w-4 h-2 rounded-full bg-orange-500 shadow transition-all'
                        : 'w-2 h-2 rounded-full bg-white/60 shadow transition-all';
                });
            };
            carrusel.onscroll = actualizarDots;
            actualizarDots();
        }
        function abrirDetallePieza(idPieza) {
            const p = PRODUCTOS_MAP[String(idPieza)];
            if (!p) return;
            idPiezaAbiertaActual = String(idPieza);

            const carrusel = document.getElementById('pieza-carrusel-fotos');
            const puntos = document.getElementById('pieza-puntos-indicadores');
            carrusel.innerHTML = '';
            puntos.innerHTML = '';

            if (p.imagenes && p.imagenes.length) {
                p.imagenes.forEach((src, idx) => {
                    const img = document.createElement('img');
                    img.src = src;
                    img.alt = p.nombre_refaccion;
                    img.className = 'w-full h-full object-contain bg-slate-950 snap-center shrink-0 cursor-zoom-in';
                    img.onclick = () => abrirLightbox(p.imagenes, idx);
                    carrusel.appendChild(img);

                    if (p.imagenes.length > 1) {
                        const dot = document.createElement('span');
                        dot.className = 'w-2 h-2 rounded-full bg-white/80 shadow';
                        puntos.appendChild(dot);
                    }
                });
            } else {
                carrusel.innerHTML = '<div class="w-full h-full flex flex-col items-center justify-center text-slate-500"><i data-lucide="package" class="w-12 h-12"></i><span class="text-xs font-bold mt-1">Sin fotos registradas</span></div>';
            }

            document.getElementById('pieza-det-id').textContent = `#${p.id}`;
            document.getElementById('pieza-det-categoria').textContent = p.categoria;
            document.getElementById('pieza-det-titulo').textContent = p.nombre_refaccion;
            document.getElementById('pieza-det-auto').textContent = p.marca.toLowerCase() === 'universal'
                ? 'Pieza Universal / Multimarca'
                : `${p.marca} ${p.modelo} (${p.ano_grupo})`;

            const precioMostrar = modoClienteActivo ? precioCliente(p) : p.precio_sugerido;
            document.getElementById('pieza-det-precio').textContent = `$${precioMostrar.toLocaleString('es-MX', { minimumFractionDigits: 2 })}`;
            const elCantDet = document.getElementById('pieza-det-cant');
            if (elCantDet) elCantDet.textContent = `Existencia: ${p.cantidad_disponible} unidad(es)`;

            const contEtiq = document.getElementById('pieza-det-etiquetas');
            contEtiq.innerHTML = '';
            (p.condicion || '').split('•').map(t => t.trim()).filter(Boolean).forEach(tag => {
                const span = document.createElement('span');
                span.className = 'text-[10px] font-extrabold px-2.5 py-1 rounded-lg bg-blue-50 text-blue-800 border border-blue-200';
                span.textContent = `✓ ${tag}`;
                contEtiq.appendChild(span);
            });

            const compatBox = document.getElementById('pieza-det-compat-box');
            if (p.compatibilidad) {
                compatBox.classList.remove('hidden');
                document.getElementById('pieza-det-compat').textContent = p.compatibilidad;
            } else {
                compatBox.classList.add('hidden');
            }

            if (ES_OPERADOR || window.AUTOSTOCK_CONFIG.ES_ALMACEN) {
                document.getElementById('pieza-det-ubicacion').textContent = p.ubicacion_fisica;
                document.getElementById('pieza-det-dueno').textContent = p.dueno_nombre;
                document.getElementById('pieza-det-costo').textContent = `$${Number(p.precio_real || 0).toLocaleString('es-MX', { minimumFractionDigits: 2 })}`;
            }

            const acciones = document.getElementById('pieza-det-acciones');
            let htmlAcc = `
                <div class="grid grid-cols-2 gap-2">
                    <button type="button" onclick="agregarAlCarrito('${p.id}', true)" class="bg-orange-500 hover:bg-orange-600 text-slate-950 font-black py-3 rounded-xl text-xs uppercase shadow">
                        + Agregar al Carrito
                    </button>
                    <button type="button" onclick="compartirPiezaWhatsApp('${p.id}')" class="bg-emerald-500 hover:bg-emerald-600 text-slate-950 font-black py-3 rounded-xl text-xs uppercase shadow">
                        Preguntar Mostrador
                    </button>
                </div>
            `;

            if (ES_OPERADOR) {
                htmlAcc += `
                    <form action="/productos/vender/${p.id}" method="POST" class="bg-slate-900 text-white p-3 rounded-2xl space-y-2 mt-2 form-con-carga" onsubmit="return confirm('¿Confirmar venta de refacción #${p.id}?');"><input type="hidden" name="csrf_token" value="${CSRF_TOKEN}">
<input type="hidden" name="csrf_token" value="${CSRF_TOKEN}">
                        <span class="text-[10px] font-extrabold uppercase text-orange-400 block">Registro de Venta en Mostrador</span>
                        <div class="grid grid-cols-2 gap-2">
                            <select name="metodo_pago" class="bg-slate-800 border border-slate-700 p-2 rounded-xl text-xs font-bold text-white">
                                <option value="Efectivo">💵 Efectivo</option>
                                <option value="Transferencia">🏦 Transferencia</option>
                            </select>
                            ${ES_ADMIN ? `<select name="tipo_cliente" class="bg-slate-800 border border-slate-700 p-2 rounded-xl text-xs font-bold text-white">
                                    <option value="Publico">👤 Público General</option>
                                    <option value="Taller">🔧 Taller</option>
                                </select>` : ''}
                        </div>
                        <button type="submit" class="w-full bg-emerald-500 hover:bg-emerald-600 text-slate-950 font-black py-2.5 rounded-xl text-xs uppercase">
                            Confirmar Venta Directa
                        </button>
                    </form>
                    <div class="grid grid-cols-${ES_ADMIN ? '2' : '1'} gap-2">
                        <form action="/productos/apartar/${p.id}" method="POST" class="form-con-carga"><input type="hidden" name="csrf_token" value="${CSRF_TOKEN}">
<input type="hidden" name="csrf_token" value="${CSRF_TOKEN}">
                            <button type="submit" class="w-full bg-amber-100 hover:bg-amber-200 text-amber-900 font-extrabold py-2.5 rounded-xl text-xs uppercase border border-amber-300">
                                ${p.apartado ? '🔓 Liberar Apartado' : '⏳ Apartar 2 Horas'}
                            </button>
                        </form>
                        ${ES_ADMIN ? `<button type="button" onclick="abrirModalEditarPieza(${p.id})" class="w-full bg-slate-800 hover:bg-slate-700 text-orange-400 font-extrabold py-2.5 rounded-xl text-xs uppercase">✏️ Editar / Fotos</button>` : ''}
                    </div>
                `;
            }

            acciones.innerHTML = htmlAcc;
            abrirModalPorId('modal-detalle-pieza');
            configurarCarruselInteractivo('pieza-carrusel-fotos', 'pieza-puntos-indicadores', 'btn-prev-pieza', 'btn-next-pieza', (p.imagenes || []).length);
            if (window.lucide) lucide.createIcons();
            activarSpinnersFormularios();
        }
           function toggleChipEtiqueta(inputId, etiqueta, btn) {
            const inp = document.getElementById(inputId);
            if (!inp) return;
            let actuales = inp.value.split('•').map(x => x.trim()).filter(Boolean);
            if (actuales.includes(etiqueta)) {
                actuales = actuales.filter(x => x !== etiqueta);
                btn.classList.remove('bg-blue-600', 'text-white', 'border-blue-600');
                btn.classList.add('bg-white', 'text-slate-700');
            } else {
                actuales.push(etiqueta);
                btn.classList.remove('bg-white', 'text-slate-700');
                btn.classList.add('bg-blue-600', 'text-white', 'border-blue-600');
            }
            inp.value = actuales.join(' • ');
        }

        let idsFotosEliminarEdit = [];
        function abrirModalEditarPieza(idPieza) {
            const p = PRODUCTOS_MAP[String(idPieza)];
            if (!p) return;
            cerrarModalActivo();

            idsFotosEliminarEdit = [];
            document.getElementById('edit-fotos-eliminar').value = '';
            document.getElementById('edit-nuevas-fotos-hidden').value = '';
            document.getElementById('edit-contador-nuevas').textContent = '';
            document.querySelector('#edit-contador-nuevas + .vista-fotos')?.remove();
            document.getElementById('edit-procedencia-hidden').value = '';
            document.getElementById('edit-procedencia-status').textContent = '';

            document.getElementById('titulo-modal-editar').textContent = `Editar Refacción #${p.id}`;
            document.getElementById('form-editar-pieza').action = `/productos/editar/${p.id}`;
            document.getElementById('form-eliminar-pieza-admin').action = `/productos/eliminar/${p.id}`;

            document.getElementById('edit-categoria').value = p.categoria;
            document.getElementById('edit-nombre').value = p.nombre_refaccion;
            document.getElementById('edit-marca').value = p.marca;
            document.getElementById('edit-modelo').value = p.modelo;
            document.getElementById('edit-ano').value = p.ano_grupo;
            document.getElementById('edit-compatibilidad').value = p.compatibilidad || '';
            document.getElementById('edit-condicion').value = p.condicion || 'Original Usada';
            document.getElementById('edit-ubicacion').value = p.ubicacion_fisica;
            document.getElementById('edit-sku').value = p.sku || '';
            document.getElementById('edit-dueno').value = String(p.dueno_id);
            document.getElementById('edit-cantidad').value = p.cantidad_disponible;
            document.getElementById('edit-real').value = p.precio_real || 0;
            document.getElementById('edit-taller').value = p.precio_taller_fijo ?? '';
            document.getElementById('edit-sugerido').value = p.precio_publico_original || p.precio_sugerido;
            document.getElementById('edit-procedencia-nota').value = p.procedencia_nota || '';

            const linkProc = document.getElementById('edit-link-procedencia');
            if (p.procedencia_url) {
                linkProc.href = p.procedencia_url;
                linkProc.classList.remove('hidden');
            } else {
                linkProc.classList.add('hidden');
            }

            const contFotos = document.getElementById('edit-fotos-actuales');
            contFotos.innerHTML = '';
            (p.imagenes_objs || []).forEach(imgObj => {
                const wrap = document.createElement('div');
                wrap.className = 'relative w-16 h-16 rounded-xl overflow-hidden border border-slate-300';
                wrap.innerHTML = `
                    <img src="${escaparHTML(imgObj.url)}" class="w-full h-full object-cover">
                    <button type="button" class="absolute top-0.5 right-0.5 bg-red-600 text-white w-5 h-5 rounded-full text-xs font-black flex items-center justify-center shadow">&times;</button>
                `;
                wrap.querySelector('button').onclick = () => {
                    idsFotosEliminarEdit.push(imgObj.id);
                    document.getElementById('edit-fotos-eliminar').value = idsFotosEliminarEdit.join(',');
                    wrap.remove();
                    mostrarToast('Foto marcada para eliminar al guardar');
                };
                contFotos.appendChild(wrap);
            });
            if (!p.imagenes_objs || !p.imagenes_objs.length) {
                contFotos.innerHTML = '<span class="text-[11px] text-slate-400">Sin fotos cargadas</span>';
            }

            abrirModalPorId('modal-editar-pieza');
        }
           // --- FILTRO MODAL INVENTARIO POR PROPIETARIO ---
        function filtrarModalInventario() {
            const filtro = document.getElementById('filtro-dueno-inventario')?.value || 'todos';
            const linkExcel = document.getElementById('link-export-excel-inv');
            const linkPdf = document.getElementById('link-export-pdf-inv');
            if (linkExcel) linkExcel.href = `/inventario/exportar/csv?dueno_id=${filtro}`;
            if (linkPdf) linkPdf.href = `/inventario/reporte/pdf?dueno_id=${filtro}`;

            let totalPiezas = 0, totalCosto = 0, totalPublico = 0;
            document.querySelectorAll('.item-inv-modal').forEach(el => {
                const esMio = el.dataset.esMio === '1';
                const duenoId = el.dataset.dueno;
                let visible = false;
                if (filtro === 'todos') visible = true;
                else if (filtro === 'mio') visible = esMio;
                else visible = (duenoId === filtro);

                el.classList.toggle('hidden', !visible);
                if (visible) {
                    const cant = parseInt(el.dataset.cant || '1', 10);
                    totalPiezas += cant;
                    totalCosto += parseFloat(el.dataset.costo || '0') * cant;
                    totalPublico += parseFloat(el.dataset.publico || '0') * cant;
                }
            });

            document.getElementById('inv-resumen-cant').textContent = totalPiezas;
            document.getElementById('inv-resumen-costo').textContent = `$${totalCosto.toLocaleString('es-MX', { minimumFractionDigits: 2 })}`;
            document.getElementById('inv-resumen-publico').textContent = `$${totalPublico.toLocaleString('es-MX', { minimumFractionDigits: 2 })}`;
        }

        // --- SELECTORES ALFABÉTICOS CON AÑOS REALES POR MODELO EN MÉXICO ---
        function obtenerAnosDeModelo(marca, modelo) {
            const rango = (RANGOS_MODELOS[marca] && RANGOS_MODELOS[marca][modelo]) ? RANGOS_MODELOS[marca][modelo] : [1995,2026];
            const lista = [];
            for (let y = rango[1]; y >= rango[0]; y--) lista.push(String(y));
            return lista;
        }

        function poblarSelectMarcas(selectEl, textoVacio = 'Todas') {
            if (!selectEl) return;
            selectEl.innerHTML = `<option value="">${textoVacio}</option>`;
            Object.keys(VEHICULOS).forEach(m => {
                const opt = document.createElement('option');
                opt.value = m;
                opt.textContent = m;
                selectEl.appendChild(opt);
            });
        }

        function poblarSelectModelos(selectModelo, marca, textoVacio = 'Todos') {
            if (!selectModelo) return;
            selectModelo.innerHTML = `<option value="">${textoVacio}</option>`;
            if (!marca || !VEHICULOS[marca]) {
                selectModelo.disabled = true;
                return;
            }
            VEHICULOS[marca].forEach(mod => {
                const opt = document.createElement('option');
                opt.value = mod;
                opt.textContent = mod;
                selectModelo.appendChild(opt);
            });
            selectModelo.disabled = false;
        }

        function poblarSelectAnos(selectAno, marca, modelo, textoVacio = 'Todos') {
            if (!selectAno) return;
            selectAno.innerHTML = `<option value="">${textoVacio}</option>`;
            if (!marca || !modelo) {
                selectAno.disabled = true;
                return;
            }
            obtenerAnosDeModelo(marca, modelo).forEach(y => {
                const opt = document.createElement('option');
                opt.value = y;
                opt.textContent = y;
                selectAno.appendChild(opt);
            });
            selectAno.disabled = false;
        }

        function coincideRangoAno(anoGrupoStr, anoBuscadoStr) {
            if (!anoBuscadoStr) return true;
            const target = parseInt(anoBuscadoStr, 10);
            if (isNaN(target)) return true;
            const nums = (anoGrupoStr || '').match(/\d{4}/g);
            if (!nums || !nums.length) return (anoGrupoStr || '').includes(anoBuscadoStr);
            if (nums.length === 1) return parseInt(nums[0], 10) === target;
            const min = Math.min(parseInt(nums[0], 10), parseInt(nums[1], 10));
            const max = Math.max(parseInt(nums[0], 10), parseInt(nums[1], 10));
            return target >= min && target <= max;
        }
              // --- BUSCADOR INTELIGENTE, DICTADO POR VOZ Y ORDENAMIENTO ---
             const TAMANO_PAGINA_CATALOGO = 24;
     let limiteVisibleCatalogo = TAMANO_PAGINA_CATALOGO;

     function aplicarPaginacionCatalogo() {
         const coincidencias = Array.from(document.querySelectorAll('.card-refaccion[data-match="1"]'));
         coincidencias.forEach((card, idx) => {
             card.classList.toggle('hidden', idx >= limiteVisibleCatalogo);
         });
         const boxPag = document.getElementById('box-paginacion-catalogo');
         const txtPag = document.getElementById('texto-paginacion-catalogo');
         if (boxPag) {
             const hayMas = coincidencias.length > limiteVisibleCatalogo;
             boxPag.classList.toggle('hidden', !hayMas);
             if (txtPag && hayMas) {
                 txtPag.textContent = `Mostrando ${Math.min(limiteVisibleCatalogo, coincidencias.length)} de ${coincidencias.length} refacciones`;
             }
         }
     }

     function cargarMasProductos() {
         limiteVisibleCatalogo += TAMANO_PAGINA_CATALOGO;
         aplicarPaginacionCatalogo();
     }
        function obtenerAplicacionesPieza(card) {
            const apps = [{
                marca: card.dataset.marca || '',
                modelo: card.dataset.modelo || '',
                ano: card.dataset.ano || ''
            }];
            const rawCompat = card.dataset.compat || '';
            if (rawCompat.startsWith('[')) {
                try {
                    JSON.parse(rawCompat).forEach(x => {
                        const rango = String(x.inicio) === String(x.fin) ? String(x.inicio) : `${x.inicio} - ${x.fin}`;
                        apps.push({ marca: x.marca, modelo: x.modelo, ano: rango });
                    });
                } catch (_) {}
            }
            return apps;
        }

        let timerLogBusqueda = null;
        function filtrarProductos() {
            const q = (document.getElementById('buscador-principal')?.value || '').trim().toLowerCase();
            if (/^[a-hj-npr-z0-9]{17}$/i.test(q)) { intentarFiltrarPorVinEnBuscador(q); return; }
            const fMarca = document.getElementById('filtro-marca')?.value || '';
            const fModelo = document.getElementById('filtro-modelo')?.value || '';
            const fAno = document.getElementById('filtro-ano')?.value || '';

            const esBusquedaId = /^#?\d+$/.test(q);
            document.getElementById('badge-modo-id')?.classList.toggle('hidden', !esBusquedaId);
            limiteVisibleCatalogo = TAMANO_PAGINA_CATALOGO;

            let visibles = 0;
            document.querySelectorAll('.card-refaccion').forEach(card => {
                const idCard = card.dataset.id || '';
                const catCard = card.dataset.categoria || '';
                const apps = obtenerAplicacionesPieza(card);
                const textoExtraApps = apps.map(a => `${a.marca} ${a.modelo} ${a.ano}`).join(' ').toLowerCase();
                const texto = `${(card.dataset.texto || '').toLowerCase()} ${textoExtraApps}`;
                const esUniv = card.dataset.universal === '1';

                let ok = true;
                let appCoincidente = apps[0];

                if (esBusquedaId) {
                    const numQ = q.replace('#', '');
                    ok = (idCard === numQ);
                } else {
                    if (q && !texto.includes(q)) ok = false;
                    if (ok && categoriaSeleccionada && catCard !== categoriaSeleccionada) ok = false;
                    if (ok && !esUniv && (fMarca || fModelo || fAno)) {
                        const matchApp = apps.find(a =>
                            (!fMarca || a.marca === fMarca) &&
                            (!fModelo || a.modelo === fModelo) &&
                            (!fAno || coincideRangoAno(a.ano, fAno))
                        );
                        if (!matchApp) ok = false;
                        else appCoincidente = matchApp;
                    }
                }

                // Adaptación dinámica de la etiqueta de vehículo en la tarjeta
                if (ok && !esUniv && appCoincidente) {
                    const subEl = card.querySelector('p.text-slate-500');
                    if (subEl) {
                        subEl.innerHTML = `${escaparHTML(appCoincidente.marca)} ${escaparHTML(appCoincidente.modelo)} <span class="text-orange-700 font-extrabold">(${escaparHTML(appCoincidente.ano)})</span>`;
                    }
                }

                card.dataset.match = ok ? '1' : '0';
                if (ok) visibles++;
                else card.classList.add('hidden');
            });

            const cont = document.getElementById('contador-resultados');
            if (cont) cont.textContent = `(${visibles})`;
            document.getElementById('box-sin-resultados')?.classList.toggle('hidden', visibles > 0);
            aplicarPaginacionCatalogo();

            clearTimeout(timerLogBusqueda);
            if (!esBusquedaId && (q.length >= 3 || fMarca)) {
                timerLogBusqueda = setTimeout(() => {
                    fetch('/api/analytics/busqueda', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ termino: q, marca: fMarca, modelo: fModelo, ano: fAno, resultados: visibles })
                    }).catch(() => {});
                }, 1600);
            }
        }

        async function consultarVin(vin) {
            const r = await fetch(`/api/vin/${encodeURIComponent(vin)}`);
            const info = await r.json().catch(() => ({}));
            if (!r.ok) throw new Error(typeof info.detail === 'string' ? info.detail : 'No se pudo consultar el VIN');
            return info;
        }

        let vinEnConsulta = '';
        async function intentarFiltrarPorVinEnBuscador(vin) {
            if (vinEnConsulta === vin) return;
            vinEnConsulta = vin;
            const entrada = document.getElementById('buscador-principal');
            try {
                const info = await consultarVin(vin);
                const elegir = (sel, coincide) => {
                    const op = [...sel.options].find(o => o.value && coincide(o.value));
                    sel.value = op ? op.value : '';
                    return sel.value;
                };
                const sMarca = document.getElementById('filtro-marca');
                const sModelo = document.getElementById('filtro-modelo');
                const sAno = document.getElementById('filtro-ano');
                const marca = elegir(sMarca, v => v.toLowerCase() === info.marca.toLowerCase());
                poblarSelectModelos(sModelo, marca);
                const modelo = elegir(sModelo, v => v.toLowerCase() === info.modelo.toLowerCase());
                poblarSelectAnos(sAno, marca, modelo);
                elegir(sAno, v => coincideRangoAno(v, info.anio));
                entrada.value = '';
                filtrarProductos();
                mostrarToast(marca && modelo ? `Vehículo detectado: ${info.resumen}` : `${info.resumen}: sin piezas registradas para este modelo`);
            } catch (error) {
                mostrarToast(error.message, 'err');
            } finally {
                vinEnConsulta = '';
            }
        }

        window.decodificarVinSuite = async () => {
            const vin = document.getElementById('rec-vin-input').value;
            const boton = document.getElementById('btn-decodificar-vin-suite');
            if (vin.length !== 17) return mostrarToast('El VIN debe tener 17 caracteres', 'err');
            if (boton.disabled) return;
            boton.disabled = true;
            boton.textContent = 'Consultando…';
            try {
                const info = await consultarVin(vin);
                const vehiculo = document.getElementById('rec-vehiculo');
                vehiculo.value = info.resumen;
                vehiculo.dispatchEvent(new Event('input', { bubbles: true }));
                const obs = document.getElementById('rec-obs');
                if (!obs.value.includes(vin)) {
                    obs.value = `${obs.value}${obs.value ? '\n' : ''}VIN: ${vin}`;
                    obs.dispatchEvent(new Event('input', { bubbles: true }));
                }
                mostrarToast(info.parcial ? `Datos parciales: ${info.resumen}. Revísalos.` : `Vehículo detectado: ${info.resumen}`);
            } catch (error) {
                mostrarToast(error.message, 'err');
            } finally {
                boton.disabled = false;
                boton.textContent = 'Autocompletar Auto';
            }
        };

        function limpiarFiltrosBusqueda() {
            const inp = document.getElementById('buscador-principal');
            const fMarca = document.getElementById('filtro-marca');
            const fModelo = document.getElementById('filtro-modelo');
            const fAno = document.getElementById('filtro-ano');
            if (inp) inp.value = '';
            categoriaSeleccionada = '';
            document.querySelectorAll('.cat-pill').forEach((b, i) => {
                b.classList.toggle('bg-blue-600', i === 0);
                b.classList.toggle('text-white', i === 0);
                b.classList.toggle('font-extrabold', i === 0);
                b.classList.toggle('bg-slate-100', i !== 0);
                b.classList.toggle('text-slate-700', i !== 0);
                b.classList.toggle('font-bold', i !== 0);
            });
            if (fMarca) fMarca.value = '';
            if (fModelo) { fModelo.innerHTML = '<option value="">--</option>'; fModelo.disabled = true; }
            if (fAno) { fAno.innerHTML = '<option value="">--</option>'; fAno.disabled = true; }
            filtrarProductos();
        }

        function ordenarCatalogo(criterio, btn) {
            document.querySelectorAll('.btn-orden').forEach(b => {
                b.classList.remove('bg-blue-600', 'text-white');
                b.classList.add('text-slate-600');
            });
            if (btn) {
                btn.classList.add('bg-blue-600', 'text-white');
                btn.classList.remove('text-slate-600');
            }
            const grid = document.getElementById('grid-productos');
            if (!grid) return;
            const cards = Array.from(grid.querySelectorAll('.card-refaccion'));
            cards.sort((a, b) => {
                if (criterio === 'menor') return parseFloat(a.dataset.precio) - parseFloat(b.dataset.precio);
                if (criterio === 'mayor') return parseFloat(b.dataset.precio) - parseFloat(a.dataset.precio);
                return parseInt(b.dataset.id, 10) - parseInt(a.dataset.id, 10);
            });
            cards.forEach(c => grid.appendChild(c));
            aplicarPaginacionCatalogo();
        }

        const btnVoz = document.getElementById('btn-voz');
        if (btnVoz && ('webkitSpeechRecognition' in window || 'SpeechRecognition' in window)) {
            const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
            const rec = new SR();
            rec.lang = 'es-MX';
            btnVoz.onclick = () => {
                btnVoz.classList.add('text-red-600', 'animate-pulse');
                mostrarToast('🎙️ Escuchando... di la pieza o auto');
                rec.start();
            };
            rec.onresult = (e) => {
                const dicho = e.results?.[0]?.[0]?.transcript || '';
                const inp = document.getElementById('buscador-principal');
                if (inp) { inp.value = dicho; filtrarProductos(); }
            };
            rec.onend = () => btnVoz.classList.remove('text-red-600', 'animate-pulse');
            rec.onerror = (e) => {
                btnVoz.classList.remove('text-red-600', 'animate-pulse');
                const bloqueado = e.error === 'not-allowed' || e.error === 'service-not-allowed';
                mostrarToast(bloqueado ? 'El micrófono está bloqueado. Actívalo en los permisos del navegador.' : 'No se entendió el audio. Intenta de nuevo.', 'err');
            };
        }
            // --- MI GARAJE ---
        let autoGarajeActivo = JSON.parse(localStorage.getItem('autostock_garaje_activo') || 'null');

        function actualizarPillGaraje() {
            const lbl = document.getElementById('label-garaje-top');
            if (!lbl) return;
            lbl.textContent = autoGarajeActivo ? `${autoGarajeActivo.modelo} ${autoGarajeActivo.ano}` : 'Mi Garaje';
        }

        function seleccionarAutoGaraje(marca, modelo, ano) {
            autoGarajeActivo = { marca, modelo, ano };
            localStorage.setItem('autostock_garaje_activo', JSON.stringify(autoGarajeActivo));
            actualizarPillGaraje();
            renderizarVistaGaraje();
            mostrarToast(`Auto activo: ${marca} ${modelo} ${ano}`);
        }

        function guardarAutoGarajeLocal(e) {
            const marca = document.getElementById('garaje-marca')?.value || '';
            const modelo = document.getElementById('garaje-modelo')?.value || '';
            const ano = document.getElementById('garaje-ano')?.value || '';
            if (marca && modelo && ano) {
                autoGarajeActivo = { marca, modelo, ano };
                localStorage.setItem('autostock_garaje_activo', JSON.stringify(autoGarajeActivo));
                actualizarPillGaraje();
            }
            if (!USUARIO_ID) {
                e.preventDefault();
                renderizarVistaGaraje();
                mostrarToast(`Vehículo guardado en este celular: ${marca} ${modelo}`);
            }
        }

        function quitarAutoGarajeLocal() {
            autoGarajeActivo = null;
            localStorage.removeItem('autostock_garaje_activo');
            actualizarPillGaraje();
            renderizarVistaGaraje();
        }

        function renderizarVistaGaraje() {
            const cardLocal = document.getElementById('garaje-local-card');
            const titLocal = document.getElementById('garaje-local-titulo');
            const grid = document.getElementById('grid-piezas-garaje');
            const tituloPiezas = document.getElementById('titulo-piezas-garaje');

            if (autoGarajeActivo && cardLocal && titLocal) {
                cardLocal.classList.remove('hidden');
                titLocal.textContent = `${autoGarajeActivo.marca} ${autoGarajeActivo.modelo} (${autoGarajeActivo.ano})`;
            } else if (cardLocal) {
                cardLocal.classList.add('hidden');
            }

            if (!grid) return;
            if (!autoGarajeActivo) {
                if (tituloPiezas) tituloPiezas.textContent = 'Piezas Compatibles';
                grid.innerHTML = '<div class="col-span-full bg-white p-6 rounded-2xl border border-slate-200 text-center text-xs text-slate-500 font-bold">Selecciona o agrega un vehículo arriba para filtrar automáticamente las refacciones compatibles.</div>';
                return;
            }

            if (tituloPiezas) tituloPiezas.textContent = `Compatibles con ${autoGarajeActivo.marca} ${autoGarajeActivo.modelo} ${autoGarajeActivo.ano}`;
            const compatibles = PRODUCTOS_LISTA.filter(p => {
                if (p.marca.toLowerCase() === 'universal') return true;
                const matchBase = (p.marca === autoGarajeActivo.marca && p.modelo === autoGarajeActivo.modelo && coincideRangoAno(p.ano_grupo, autoGarajeActivo.ano));
                const matchCruzada = (p.compatibilidad || '').toLowerCase().includes(autoGarajeActivo.modelo.toLowerCase());
                return matchBase || matchCruzada;
            });

            if (!compatibles.length) {
                grid.innerHTML = '<div class="col-span-full bg-white p-6 rounded-2xl border border-slate-200 text-center text-xs text-slate-500 font-bold">No hay refacciones en stock para este modelo ahora mismo. Usa el botón de arriba para pedirla en "¿Quién la tiene?".</div>';
                return;
            }

                grid.innerHTML = compatibles.map(p => {
                const precioMostrar = obtenerPrecioItemCarrito(p);
                return `
                    <div onclick="abrirDetallePieza(${p.id})" class="bg-white rounded-2xl border border-slate-200 overflow-hidden shadow-sm cursor-pointer">
                        <div class="aspect-[4/3] bg-slate-100 relative">
                            ${p.imagenes?.length ? `<img src="${escaparHTML(p.imagenes[0])}" class="w-full h-full object-cover">` : ''}
                            <span class="absolute top-1.5 left-1.5 bg-slate-900/85 text-white text-[9px] font-black px-1.5 py-0.5 rounded">#${p.id}</span>
                        </div>
                        <div class="p-2.5">
                            <p class="font-extrabold text-xs text-slate-900 truncate">${escaparHTML(p.nombre_refaccion)}</p>
                            <p class="font-black text-emerald-700 text-sm mt-1">$${Number(precioMostrar || 0).toLocaleString('es-MX')}</p>
                        </div>
                    </div>
                `;
            }).join('');
        }

        function pedirPiezaDeMiGaraje() {
            cambiarVista('mercado');
            activarSubtabMercado('busco');
            if (autoGarajeActivo) {
                const inpVeh = document.getElementById('input-urgente-vehiculo');
                if (inpVeh) inpVeh.value = `${autoGarajeActivo.marca} ${autoGarajeActivo.modelo} ${autoGarajeActivo.ano}`;
            }
        }

        function rellenarAutoEnForo() {
            if (!autoGarajeActivo) {
                mostrarToast('Primero guarda un auto en Mi Garaje', 'err');
                return;
            }
            const inp = document.getElementById('input-foro-vehiculo');
            if (inp) inp.value = `${autoGarajeActivo.marca} ${autoGarajeActivo.modelo} ${autoGarajeActivo.ano}`;
        }
                 // --- FAVORITOS Y CARRITO SINCRONIZADOS ---
        let favoritos = JSON.parse(localStorage.getItem('autostock_favoritos') || '[]').filter(id => PRODUCTOS_MAP[String(id)]);
        localStorage.setItem('autostock_favoritos', JSON.stringify(favoritos));

        function cargarCarritoSeguro() {
            const raw = JSON.parse(localStorage.getItem('autostock_carrito') || '[]');
            let huboAgotados = false;
            const limpio = [];
            raw.forEach(item => {
                const id = typeof item === 'object' ? String(item.id) : String(item);
                const qty = typeof item === 'object' ? (parseInt(item.qty, 10) || 1) : 1;
                const prod = PRODUCTOS_MAP[id];
                if (!prod || prod.cantidad_disponible <= 0) { huboAgotados = true; }
                else { limpio.push({ id, qty: Math.min(qty, prod.cantidad_disponible) }); }
            });
            localStorage.setItem('autostock_carrito', JSON.stringify(limpio));
            if (huboAgotados) setTimeout(() => mostrarToast('⚠️ Una pieza de tu carrito se vendió y fue retirada', 'err'), 600);
            return limpio;
        }
        let carrito = cargarCarritoSeguro();

        function actualizarBadges() {
            const totalUnidades = carrito.reduce((acc, item) => acc + (item.qty || 1), 0);
            const bCart = document.getElementById('badge-cart');
            if (bCart) { bCart.textContent = totalUnidades; bCart.classList.toggle('hidden', totalUnidades === 0); }
            const bCartDesk = document.getElementById('badge-cart-desk');
            if (bCartDesk) { bCartDesk.textContent = totalUnidades; bCartDesk.classList.toggle('hidden', totalUnidades === 0); }
            const bFav = document.getElementById('badge-fav-menu');
            if (bFav) {
                bFav.textContent = favoritos.length;
                bFav.classList.toggle('hidden', favoritos.length === 0);
            }
            favoritos.forEach(id => {
                const btn = document.getElementById(`fav-btn-${id}`);
                if (btn) btn.innerHTML = '<i data-lucide="heart" class="w-3.5 h-3.5 text-red-500 fill-red-500"></i>';
            });
            if (window.lucide) lucide.createIcons();
        }

        function toggleFavorito(id) {
            id = String(id);
            if (favoritos.includes(id)) {
                favoritos = favoritos.filter(x => x !== id);
                const btn = document.getElementById(`fav-btn-${id}`);
                if (btn) btn.innerHTML = '<i data-lucide="heart" class="w-3.5 h-3.5 text-slate-500"></i>';
                mostrarToast('Quitado de favoritos');
            } else {
                favoritos.push(id);
                mostrarToast('Guardado en favoritos ❤️');
            }
            localStorage.setItem('autostock_favoritos', JSON.stringify(favoritos));
            actualizarBadges();
            if (vistaActual === 'favoritos') renderizarFavoritos();
        }

        function renderizarFavoritos() {
            const cont = document.getElementById('contenedor-favoritos');
            if (!cont) return;
            if (!favoritos.length) {
                cont.innerHTML = '<div class="col-span-full bg-white p-6 rounded-2xl border border-slate-200 text-center text-xs text-slate-500 font-bold">No tienes refacciones en favoritos.</div>';
                return;
            }
            cont.innerHTML = favoritos.map(id => {
                const p = PRODUCTOS_MAP[id];
                if (!p) return '';
                return `
                    <div class="bg-white p-3 rounded-2xl border border-slate-200 flex items-center justify-between gap-3">
                        <div class="cursor-pointer flex-1" onclick="abrirDetallePieza(${p.id})">
                            <span class="text-[10px] font-black text-orange-600">#${p.id}</span>
                            <h4 class="font-extrabold text-sm text-slate-900">${escaparHTML(p.nombre_refaccion)}</h4>
                            <p class="text-xs text-slate-500">${escaparHTML(p.marca)} ${escaparHTML(p.modelo)} (${escaparHTML(p.ano_grupo)})</p>
                            <p class="font-black text-emerald-700 text-sm mt-1">$${Number(p.precio_sugerido).toLocaleString('es-MX')}</p>
                        </div>
                        <div class="flex flex-col gap-1.5">
                            <button type="button" onclick="agregarAlCarrito('${p.id}', true)" class="bg-orange-500 text-slate-950 font-black text-[11px] px-3 py-1.5 rounded-xl">Carrito</button>
                            <button type="button" onclick="toggleFavorito('${p.id}')" class="text-[11px] text-red-600 font-bold">Quitar</button>
                        </div>
                    </div>
                `;
            }).join('');
        }

        function agregarAlCarrito(id, cerrarAntes = false) {
            id = String(id);
            const prod = PRODUCTOS_MAP[id];
            if (!prod) return;
            const existente = carrito.find(x => x.id === id);
            if (existente) {
                if (existente.qty < prod.cantidad_disponible) {
                    existente.qty += 1;
                    mostrarToast(`Cantidad actualizada (${existente.qty} uds) 🛒`);
                } else {
                    mostrarToast(`Máximo disponible: ${prod.cantidad_disponible} unidad(es)`, 'err');
                }
            } else {
                carrito.push({ id, qty: 1 });
                mostrarToast('Agregado al carrito 🛒');
            }
            localStorage.setItem('autostock_carrito', JSON.stringify(carrito));
            actualizarBadges();
            if (cerrarAntes) cerrarModalActivo();
        }

        function cambiarCantidadCarrito(id, delta) {
            id = String(id);
            const prod = PRODUCTOS_MAP[id];
            const idx = carrito.findIndex(x => x.id === id);
            if (idx === -1 || !prod) return;
            const nuevaQty = carrito[idx].qty + delta;
            if (nuevaQty <= 0) carrito.splice(idx, 1);
            else if (nuevaQty > prod.cantidad_disponible) { mostrarToast(`Solo hay ${prod.cantidad_disponible} en bodega`, 'err'); return; }
            else carrito[idx].qty = nuevaQty;
            localStorage.setItem('autostock_carrito', JSON.stringify(carrito));
            actualizarBadges();
            renderizarCarrito();
        }

        function quitarDelCarrito(id) {
            carrito = carrito.filter(x => x.id !== String(id));
            localStorage.setItem('autostock_carrito', JSON.stringify(carrito));
            actualizarBadges();
            renderizarCarrito();
        }

        function vaciarCarrito() {
            carrito = [];
            localStorage.setItem('autostock_carrito', JSON.stringify(carrito));
            actualizarBadges();
            renderizarCarrito();
        }
            function obtenerPrecioItemCarrito(p) {
            const base = Number(p.precio_sugerido || 0);
            return modoClienteActivo ? precioCliente(p) : base;
        }

        function renderizarCarrito() {
            const cont = document.getElementById('contenedor-carrito');
            const res = document.getElementById('resumen-carrito');
            if (!cont || !res) return;

            if (!carrito.length) {
                cont.innerHTML = '<div class="bg-white p-8 rounded-2xl border border-slate-200 text-center text-xs text-slate-500 font-bold">Tu carrito está vacío. Agrega refacciones desde el catálogo.</div>';
                res.classList.add('hidden');
                return;
            }

                        res.classList.remove('hidden');
            cont.innerHTML = carrito.map(item => {
                const p = PRODUCTOS_MAP[item.id];
                if (!p) return '';
                const unitario = obtenerPrecioItemCarrito(p);
                const publico = Number(p.precio_publico_original || unitario);
                const ahorro = Math.max(0, publico - unitario) * item.qty;
                const dinero = (v) => `$${v.toLocaleString('es-MX', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
                const foto = p.imagenes?.[0] || '/static/logo.png';
                return `
                    <article class="bg-white rounded-2xl border border-slate-200 shadow-sm p-3 flex gap-3">
                        <img src="${escaparHTML(foto)}" alt="" class="w-20 h-20 rounded-xl object-cover bg-slate-100 shrink-0">
                        <div class="flex-1 min-w-0 space-y-2">
                            <div class="flex justify-between gap-2">
                                <div class="min-w-0">
                                    <span class="text-[10px] font-black text-orange-600">#${p.id}</span>
                                    <h4 class="font-extrabold text-sm text-slate-900 leading-tight">${escaparHTML(p.nombre_refaccion)}</h4>
                                    <p class="text-[11px] text-slate-500">${escaparHTML(p.marca)} ${escaparHTML(p.modelo)} • ${dinero(unitario)} c/u</p>
                                </div>
                                <button type="button" onclick="quitarDelCarrito('${p.id}')" aria-label="Quitar" class="w-10 h-10 shrink-0 text-slate-400 text-xl">&times;</button>
                            </div>
                            <div class="flex items-center justify-between gap-2">
                                <div class="flex items-center rounded-xl border border-slate-300">
                                    <button type="button" onclick="cambiarCantidadCarrito('${p.id}', -1)" aria-label="Menos" class="w-10 h-10 font-black text-lg">−</button>
                                    <span class="w-8 text-center text-sm font-black">${item.qty}</span>
                                    <button type="button" onclick="cambiarCantidadCarrito('${p.id}', 1)" aria-label="Más" class="w-10 h-10 font-black text-lg">+</button>
                                </div>
                                <div class="text-right">
                                    <span class="font-black text-base text-slate-900 block">${dinero(unitario * item.qty)}</span>
                                    ${ahorro >= 0.01 && !modoClienteActivo ? `<span class="text-[11px] font-bold text-emerald-600">Ahorras ${dinero(ahorro)}</span>` : ''}
                                </div>
                            </div>
                        </div>
                    </article>`;
            }).join('');

            recalcularCarrito();
        }

        function recalcularCarrito() {
            let subPiezas = 0;
            carrito.forEach(item => {
                const p = PRODUCTOS_MAP[item.id];
                if (p) subPiezas += obtenerPrecioItemCarrito(p) * item.qty;
            });

            const mod = document.querySelector('input[name="modalidad_entrega"]:checked')?.value || 'patio';
            const boxZona = document.getElementById('box-zona-envio');
            const rowEnvio = document.getElementById('carrito-row-envio');
            let costoEnvio = 0;

            if (mod === 'domicilio') {
                boxZona?.classList.remove('hidden');
                rowEnvio?.classList.remove('hidden');
                const valZona = (document.getElementById('select-zona-envio')?.value || '0|').split('|');
                costoEnvio = parseFloat(valZona[0] || '0');
            } else {
                boxZona?.classList.add('hidden');
                rowEnvio?.classList.add('hidden');
                costoEnvio = 0;
            }

            const total = subPiezas + costoEnvio;
            document.getElementById('carrito-sub-piezas').textContent = `$${subPiezas.toLocaleString('es-MX', { minimumFractionDigits: 2 })}`;
            document.getElementById('carrito-sub-envio').textContent = `$${costoEnvio.toLocaleString('es-MX', { minimumFractionDigits: 2 })}`;
            document.getElementById('carrito-total-final').textContent = `$${total.toLocaleString('es-MX', { minimumFractionDigits: 2 })}`;
        }

        function compartirPiezaWhatsApp(id) {
            const p = PRODUCTOS_MAP[String(id)];
            if (!p) return;
            const msg = `Hola AutoStock Mayab Cancún, me interesa la pieza #${p.id}: ${p.nombre_refaccion} (${p.marca} ${p.modelo} ${p.ano_grupo}) en $${Number(modoClienteActivo ? precioCliente(p) : p.precio_sugerido).toLocaleString('es-MX')}. ¿Sigue disponible?`;
            window.open(`https://wa.me/${WHATSAPP_MOSTRADOR}?text=${encodeURIComponent(msg)}`, '_blank');
        }

        function enviarPedidoWhatsApp() {
            if (!carrito.length) return;
            const cliente = (document.getElementById('carrito-cliente-nombre')?.value || '').trim();
            const mod = document.querySelector('input[name="modalidad_entrega"]:checked')?.value || 'patio';
            const pago = document.querySelector('input[name="forma_pago"]:checked')?.value || 'Efectivo';

            const direccion = document.getElementById('direccion-envio-texto');
            if (mod === 'domicilio' && !direccion?.value.trim()) {
                direccion?.focus();
                return mostrarToast('Escribe la dirección de entrega', 'err');
            }

            let lineas = [`*PEDIDO AUTOSTOCK MAYAB CANCÚN*`];
            if (cliente) lineas.push(`Cliente: ${cliente}`);
            lineas.push(`Forma de Pago: ${pago}`);
            lineas.push(`\n*Refacciones:*`);

            let sub = 0;
                        carrito.forEach(item => {
                const p = PRODUCTOS_MAP[item.id];
                if (p) {
                    const pr = obtenerPrecioItemCarrito(p);
                    const totItem = pr * item.qty;
                    sub += totItem;
                    lineas.push(`• (${item.qty}x) #${p.id} ${p.nombre_refaccion} (${p.marca} ${p.modelo}) — $${totItem.toLocaleString('es-MX')}`);
                }
            });

            let envio = 0;
            if (mod === 'domicilio') {
                const partes = (document.getElementById('select-zona-envio')?.value || '0|Cancún').split('|');
                envio = parseFloat(partes[0] || '0');
                const dir = (document.getElementById('direccion-envio-texto')?.value || '').trim();
                lineas.push(`\nEntrega: Envío Local (${partes[1] || 'Cancún'}) — $${envio}`);
                if (dir) lineas.push(`Dirección: ${dir}`);
            } else {
                lineas.push(`\nEntrega: Recoger en Patio (Ruta 5 / Av. Tulum)`);
            }

            const nota = (document.getElementById('carrito-nota')?.value || '').trim();
            if (nota) lineas.push(`Nota: ${nota}`);

            lineas.push(`\n*TOTAL A PAGAR: $${(sub + envio).toLocaleString('es-MX', { minimumFractionDigits: 2 })} MXN*`);
            window.open(`https://wa.me/${WHATSAPP_MOSTRADOR}?text=${encodeURIComponent(lineas.join('\n'))}`, '_blank');
        }
         // --- MODAL COTIZADOR DE TALLER PROFESIONAL (MARCA BLANCA + IVA OPCIONAL) ---
        let subtabMercadoActual = 'todo';

        function abrirFormMercado(tipo) {
            const form = document.getElementById('form-nuevo-anuncio');
            const titulo = document.getElementById('titulo-form-mercado');
            const lblPrecio = document.getElementById('label-precio-mercado');
            const inpSub = document.getElementById('input-es-subasta');
            if (!form) return;
            form.classList.remove('hidden');
            if (tipo === 'subasta') {
                inpSub.value = 'si';
                titulo.textContent = 'Nueva Subasta Rápida 24h';
                lblPrecio.textContent = 'Precio Inicial ($ MXN)';
            } else {
                inpSub.value = 'no';
                titulo.textContent = 'Nueva Publicación en Cancún';
                lblPrecio.textContent = 'Precio ($ MXN)';
            }
            form.scrollIntoView({ behavior: 'smooth', block: 'center' });
        }

        function _pintarSubtabs(selector, btnActivo, claseBase) {
            document.querySelectorAll(selector).forEach(b => {
                b.className = `${claseBase} bg-white text-slate-600 font-bold transition`;
            });
            if (btnActivo) {
                btnActivo.className = `${claseBase} bg-blue-600 text-white font-extrabold shadow-sm transition`;
            }
        }

        function activarSubtabMercado(tab, btn) {
            subtabMercadoActual = tab;
            const objetivo = btn || document.getElementById(`btn-subtab-${tab}`);
            _pintarSubtabs('.subtab-mercado', objetivo, 'subtab-mercado flex-1 py-2 px-1.5 rounded-xl text-[11px] inline-flex items-center justify-center gap-1');
            document.getElementById('panel-mercado-grid')?.classList.toggle('hidden', tab === 'busco' || tab === 'mensajes');
            document.getElementById('panel-mercado-busco')?.classList.toggle('hidden', tab !== 'busco');
            document.getElementById('panel-mercado-mensajes')?.classList.toggle('hidden', tab !== 'mensajes');
            if (tab === 'mensajes') cargarBandejaMercado();
            else filtrarMercadoLocal();
        }

        async function abrirWhatsAppMercado(id, tipo, texto) {
            const ventana = window.open('', '_blank');
            try {
                const r = await fetch(`/mercado/contacto/${id}?tipo=${tipo}`);
                if (!r.ok) throw new Error();
                const { telefono } = await r.json();
                const url = `https://wa.me/${telefono}?text=${encodeURIComponent(texto)}`;
                if (ventana) { ventana.opener = null; ventana.location = url; } else { window.location.href = url; }
            } catch (e) {
                ventana?.close();
                alert('No fue posible abrir el contacto.');
            }
        }

        function argJS(v) { return escaparHTML(JSON.stringify(String(v ?? ''))); }

        function escaparHTML(str) {
            return String(str ?? '')
                .replace(/&/g, '&amp;')
                .replace(/</g, '&lt;')
                .replace(/>/g, '&gt;')
                .replace(/"/g, '&quot;')
                .replace(/'/g, '&#39;');
                }
        
        function renderizarMercadoLocal() {
            const grid = document.getElementById('grid-anuncios-mercado');
            if (!grid) return;
            if (!ANUNCIOS_LISTA.length) {
                grid.innerHTML = '<div class="col-span-full bg-white p-6 rounded-2xl border border-slate-200 text-center text-xs text-slate-500 font-bold">Aún no hay anuncios publicados en Mercado Local.</div>';
                return;
            }
            grid.innerHTML = ANUNCIOS_LISTA.map(a => {
                const precio = a.es_subasta ? a.puja_actual : a.precio;
                const img = (a.imagenes && a.imagenes.length)
                    ? `<img src="${escaparHTML(a.imagenes[0])}" class="w-full h-full object-cover">`
                    : `<div class="w-full h-full flex items-center justify-center text-slate-400 text-xs">Sin foto</div>`;
                const badge = a.es_subasta
                    ? `<span class="countdown-subasta absolute top-1.5 left-1.5 bg-purple-600 text-white text-[9px] font-black px-1.5 py-0.5 rounded" data-fin="${escaparHTML(a.subasta_fin || '')}">Subasta 24h</span>`
                    : '';
                return `
                    <div onclick="abrirDetalleMercado(${a.id})" class="card-mercado bg-white rounded-2xl border border-slate-200 overflow-hidden shadow-sm cursor-pointer" data-subasta="${a.es_subasta ? '1' : '0'}" data-texto="${escaparHTML((a.titulo + ' ' + (a.zona_cancun || '') + ' ' + (a.categoria || '')).toLowerCase())}">
                        <div class="aspect-[4/3] bg-slate-100 relative overflow-hidden">${img}${badge}</div>
                        <div class="p-2.5">
                            <h4 class="font-extrabold text-xs text-slate-900 truncate">${escaparHTML(a.titulo)}</h4>
                            <p class="text-[10px] text-slate-500 truncate">${escaparHTML(a.zona_cancun || 'Cancún')}</p>
                            <p class="font-black text-orange-600 text-sm mt-1">$${Number(precio || 0).toLocaleString('es-MX')}</p>
                        </div>
                    </div>
                `;
            }).join('');
        }
                                                                                          
        function filtrarMercadoLocal() {
            const q = (document.getElementById('filtro-texto-mercado')?.value || '').trim().toLowerCase();
            document.querySelectorAll('.card-mercado').forEach(card => {
                const esSub = card.dataset.subasta === '1';
                const txt = (card.dataset.texto || '').toLowerCase();
                let ok = true;
                if (subtabMercadoActual === 'subastas' && !esSub) ok = false;
                if (q && !txt.includes(q)) ok = false;
                card.classList.toggle('hidden', !ok);
            });
        }
        function abrirDetalleMercado(idAnuncio) {
            const a = ANUNCIOS_MAP[String(idAnuncio)];
            if (!a) return;

            const carrusel = document.getElementById('detalle-carrusel-fotos');
            const puntos = document.getElementById('detalle-puntos-indicadores');
            carrusel.innerHTML = '';
            puntos.innerHTML = '';

            if (a.imagenes && a.imagenes.length) {
                a.imagenes.forEach((src, idx) => {
                    const img = document.createElement('img');
                    img.src = src;
                    img.className = 'w-full h-full object-contain bg-slate-950 snap-center shrink-0 cursor-zoom-in';
                    img.onclick = () => abrirLightbox(a.imagenes, idx);
                    carrusel.appendChild(img);
                    if (a.imagenes.length > 1) {
                        const dot = document.createElement('span');
                        dot.className = 'w-2 h-2 rounded-full bg-white/80 shadow';
                        puntos.appendChild(dot);
                    }
                });
            } else {
                carrusel.innerHTML = '<div class="w-full h-full flex items-center justify-center text-slate-500 text-xs font-bold">Sin fotos publicadas</div>';
            }

            document.getElementById('detalle-categoria').textContent = a.categoria;
            document.getElementById('detalle-titulo').textContent = a.titulo;
            const precioAct = a.es_subasta ? a.puja_actual : a.precio;
            document.getElementById('detalle-precio').textContent = `$${Number(precioAct).toLocaleString('es-MX', { minimumFractionDigits: 2 })}`;
            document.getElementById('detalle-zona').innerHTML = `<i data-lucide="map-pin" class="w-3.5 h-3.5 text-orange-500"></i> ${escaparHTML(a.zona_cancun)}`;
            document.getElementById('detalle-autor').innerHTML = `<i data-lucide="user" class="w-3.5 h-3.5 text-slate-400"></i> ${escaparHTML(a.autor_nombre)}`;
            document.getElementById('detalle-fecha').textContent = a.fecha;
            document.getElementById('detalle-descripcion').textContent = a.descripcion;

            const boxSub = document.getElementById('detalle-box-subasta');
            const formPujar = document.getElementById('form-pujar-subasta');
            const histPujas = document.getElementById('detalle-historial-pujas');

                if (a.es_subasta) {
                boxSub.classList.remove('hidden');
                const tiempoEl = document.getElementById('detalle-tiempo-subasta');
                tiempoEl.classList.add('countdown-subasta');
                tiempoEl.dataset.fin = a.subasta_fin || '';
                tiempoEl.textContent = a.subasta_expirada ? 'Finalizada' : 'Calculando...';

                document.getElementById('detalle-ganador-info').textContent = a.ganador_nombre
                    ? `Postor líder: ${a.ganador_nombre}`
                    : 'Sin pujas todavía — ¡Sé el primero!';

                const expirada = a.subasta_expirada || (a.subasta_fin && new Date(a.subasta_fin) <= new Date());
                if (!a.vendido && !expirada) {
                    formPujar.classList.remove('hidden');
                    formPujar.action = `/mercado/pujar/${a.id}`;
                    const minPuja = Number(a.puja_actual || a.precio) + 50;
                    const inpPuja = document.getElementById('input-monto-puja');
                    inpPuja.min = minPuja;
                    inpPuja.value = minPuja;
                } else {
                    formPujar.classList.add('hidden');
                }

                if (a.historial_pujas && a.historial_pujas.length) {
                    histPujas.innerHTML = a.historial_pujas.map((pj, idx) => `
                        <div class="flex justify-between items-center py-1 border-b border-purple-200/60 last:border-0 ${idx === 0 ? 'font-black text-purple-950' : 'text-purple-800'}">
                            <span class="flex items-center gap-1">${escaparHTML(pj.nombre)} <span class="inline-flex items-center gap-0.5 text-[10px] ${pj.strikes ? 'text-red-600' : 'text-emerald-700'}"><i data-lucide="${pj.strikes ? 'alert-triangle' : 'shield-check'}" class="w-3 h-3"></i>${pj.strikes || 0} strikes</span></span>
                            <span class="font-extrabold">$${Number(pj.monto).toLocaleString('es-MX')}</span>
                        </div>
                    `).join('');
                } else {
                    histPujas.innerHTML = '<p class="text-[11px] text-purple-700 italic">Aún no hay pujas registradas.</p>';
                }
                actualizarCountdownsSubastas();
            } else {
                boxSub.classList.add('hidden');
                        }

            const acc = document.getElementById('detalle-acciones-usuario');
            let html = '';
            if (!USUARIO_ID) {
                html += `<button type="button" id="btn-chat-mercado-det" class="w-full bg-slate-900 hover:bg-slate-800 text-orange-400 font-black py-3 rounded-xl text-xs uppercase shadow"><i data-lucide="message-square" class="w-4 h-4 inline"></i> Enviar Mensaje Privado</button>`;
            } else if (USUARIO_ID !== a.usuario_id && !a.vendido) {
                html += `<button type="button" onclick="abrirChatMercado(${a.id}, ${a.usuario_id}, ${argJS(a.autor_nombre)}, ${argJS(a.titulo)})" class="w-full bg-slate-900 hover:bg-slate-800 text-orange-400 font-black py-3 rounded-xl text-xs uppercase shadow">💬 Enviar Mensaje Privado</button>`;
                if (a.mostrar_whatsapp) {
                    html += `<button type="button" onclick="abrirWhatsAppMercado(${a.id}, 'autor', ${argJS('Hola ' + a.autor_nombre + ', vi tu publicación "' + a.titulo + '" en AutoStock Mayab Cancún.')})" class="block w-full bg-emerald-500 hover:bg-emerald-600 text-slate-950 font-black py-3 rounded-xl text-xs uppercase text-center shadow">WhatsApp del Vendedor</button>`;
                }
            }

            if (USUARIO_ID && (USUARIO_ID === a.usuario_id || ES_ADMIN)) {
                if (a.es_subasta && a.ganador_id && !a.vendido) {
                    html += `<button type="button" onclick="abrirWhatsAppMercado(${a.id}, 'ganador', ${argJS('Hola ' + a.ganador_nombre + ', ganaste la subasta de "' + a.titulo + '" en AutoStock Mayab Cancún.')})" class="block w-full bg-emerald-500 hover:bg-emerald-600 text-slate-950 font-black py-3 rounded-xl text-xs uppercase text-center shadow">WhatsApp del Ganador</button>`;
                    if (a.subasta_expirada || (a.subasta_fin && new Date(a.subasta_fin) <= new Date())) html += `
                        <form action="/mercado/subasta-incumplida/${a.id}" method="POST" class="form-con-carga" onsubmit="return confirm('¿Reportar que el ganador no concretó? Se le aplicará 1 strike y la subasta pasará al 2do postor o se reactivará 24h.');"><input type="hidden" name="csrf_token" value="${CSRF_TOKEN}">
                            <button type="submit" class="w-full bg-amber-100 hover:bg-amber-200 text-amber-950 border border-amber-300 font-extrabold py-2.5 rounded-xl text-xs uppercase">⚠️ No Concretó (Pasar al 2.º Lugar / Reactivar)</button>
                        </form>
                    `;
                }
                const bloqueada = a.es_subasta && (a.historial_pujas || []).length > 0 && !ES_ADMIN;
                if (!bloqueada) html += `<button type="button" onclick="abrirModalEditarMercado(${a.id})" class="w-full bg-orange-100 hover:bg-orange-200 text-orange-950 border border-orange-300 font-extrabold py-2.5 rounded-xl text-xs uppercase">✏️ Editar Publicación</button>`;
                if (!a.vendido) {
                    html += `
                        <form action="/mercado/vendido/${a.id}" method="POST" class="form-con-carga"><input type="hidden" name="csrf_token" value="${CSRF_TOKEN}">
                            <button type="submit" class="w-full bg-slate-800 text-white font-extrabold py-2.5 rounded-xl text-xs uppercase">✅ Marcar como Vendido</button>
                        </form>
                    `;
                }
                if (!bloqueada) html += `
                    <form action="/mercado/eliminar/${a.id}" method="POST" class="form-con-carga" onsubmit="return confirm('¿Eliminar esta publicación permanentemente?');"><input type="hidden" name="csrf_token" value="${CSRF_TOKEN}">
                        <button type="submit" class="w-full bg-red-50 text-red-700 border border-red-200 font-extrabold py-2 rounded-xl text-xs uppercase">🗑️ Eliminar Publicación</button>
                    </form>
                `;
            }

            acc.innerHTML = html;
            document.getElementById('btn-chat-mercado-det')?.addEventListener('click', () => {
                cerrarModalActivo();
                abrirModalPorId('modal-login');
                mostrarToast('Inicia sesión para enviar mensajes');
            });
            abrirModalPorId('modal-detalle-mercado');
            configurarCarruselInteractivo('detalle-carrusel-fotos', 'detalle-puntos-indicadores', 'btn-prev-mercado', 'btn-next-mercado', (a.imagenes || []).length);
            if (window.lucide) lucide.createIcons();
            activarSpinnersFormularios();
        }

        function abrirModalEditarMercado(idAnuncio) {
            const a = ANUNCIOS_MAP[String(idAnuncio)];
            if (!a) return;
            cerrarModalActivo();
            document.getElementById('form-editar-mercado').action = `/mercado/editar/${a.id}`;
            document.getElementById('edit-merc-titulo').value = a.titulo || '';
            document.getElementById('edit-merc-categoria').value = a.categoria || 'Otros';
            document.getElementById('edit-merc-precio').value = a.precio || 0;
            document.getElementById('edit-merc-zona').value = a.zona_cancun || '';
            document.getElementById('edit-merc-descripcion').value = a.descripcion || '';
            document.getElementById('edit-merc-nuevas-fotos').value = '';
            document.querySelector('#edit-merc-contador-fotos + .vista-fotos')?.remove();
            document.getElementById('edit-merc-contador-fotos').textContent = '';
            abrirModalPorId('modal-editar-mercado');
        }

                let chatActual = { anuncioId: 0, otroId: 0 };
        async function cargarBandejaMercado() {
            if (!USUARIO_ID) return;
            try {
                const r = await fetch('/mercado/mensajes/bandeja');
                const d = await r.json();
                const badge = document.getElementById('badge-mensajes-mercado');
                if (badge) {
                    badge.textContent = d.no_leidos || 0;
                    badge.classList.toggle('hidden', !d.no_leidos);
                }
                const cont = document.getElementById('lista-hilos-mercado');
                if (!cont) return;
                if (!d.hilos || !d.hilos.length) {
                    cont.innerHTML = '<div class="bg-white p-6 rounded-2xl border border-slate-200 text-center text-xs text-slate-500 font-bold">Aún no tienes mensajes privados en Mercado Local.</div>';
                    return;
                }
                cont.innerHTML = d.hilos.map(h => `
                    <div onclick="abrirChatMercado(${h.anuncio_id}, ${h.otro_id}, ${argJS(h.otro_nombre)}, ${argJS(h.anuncio_titulo)})" class="bg-white p-3.5 rounded-2xl border ${h.sin_leer ? 'border-orange-500 bg-orange-50/30' : 'border-slate-200'} shadow-sm cursor-pointer flex justify-between items-center gap-2">
                        <div class="min-w-0">
                            <div class="flex items-center gap-1.5">
                                ${h.sin_leer ? '<span class="w-2 h-2 rounded-full bg-orange-500"></span>' : ''}
                                <span class="font-extrabold text-xs text-slate-900">${escaparHTML(h.otro_nombre)}</span>
                                <span class="text-[10px] text-slate-400">• ${escaparHTML(h.fecha)}</span>
                            </div>
                            <p class="text-[11px] font-bold text-orange-700 truncate">${escaparHTML(h.anuncio_titulo)}</p>
                            <p class="text-xs text-slate-600 truncate mt-0.5">${escaparHTML(h.ultimo_texto)}</p>
                        </div>
                        <span class="text-xs font-black text-slate-400">→</span>
                    </div>
                `).join('');
            } catch (_) {}
        }

        async function abrirChatMercado(anuncioId, otroId, otroNombre, tituloAnuncio) {
            cerrarModalActivo();
            chatActual = { anuncioId, otroId };
            document.getElementById('chat-merc-usuario').textContent = otroNombre;
            document.getElementById('chat-merc-anuncio').textContent = tituloAnuncio;
            abrirModalPorId('modal-chat-mercado');
            await refrescarHiloChat();
        }

        let firmaHiloChat = '';

        async function refrescarHiloChat(silencioso = false) {
            if (!chatActual.anuncioId) return;
            const box = document.getElementById('chat-merc-historial');
            const hilo = `${chatActual.anuncioId}/${chatActual.otroId}`;
            if (!silencioso) {
                firmaHiloChat = '';
                box.innerHTML = '<p class="text-center text-xs text-slate-400 py-4">Cargando...</p>';
            }
            let d;
            try {
                const r = await fetch(`/mercado/mensajes/hilo/${hilo}`);
                d = await r.json();
            } catch (_) { return; }
            const firma = hilo + JSON.stringify(d.mensajes || []);
            if (hilo !== `${chatActual.anuncioId}/${chatActual.otroId}` || firma === firmaHiloChat) return;
            firmaHiloChat = firma;
            if (d.ok) {
                box.innerHTML = d.mensajes.length ? d.mensajes.map(m => `
                    <div class="flex flex-col ${m.es_mio ? 'items-end' : 'items-start'}">
                        <div class="max-w-[82%] px-3 py-2 rounded-2xl text-xs ${m.es_mio ? 'bg-slate-900 text-white rounded-br-sm' : 'bg-white border border-slate-200 text-slate-800 rounded-bl-sm'}">
                            <p>${escaparHTML(m.texto)}</p>
                            <span class="block text-[9px] mt-1 ${m.es_mio ? 'text-slate-400 text-right' : 'text-slate-400'}">${escaparHTML(m.hora)}</span>
                        </div>
                    </div>
                `).join('') : '<p class="text-center text-xs text-slate-400 py-6">Inicia la conversación enviando un mensaje.</p>';
                box.scrollTop = box.scrollHeight;
                cargarBandejaMercado();
            }
        }

        function usarRespuestaRapidaChat(txt) {
            const inp = document.getElementById('chat-merc-input');
            if (inp) { inp.value = txt; inp.focus(); }
        }

        async function enviarMensajeChatMercado(e) {
            e.preventDefault();
            const inp = document.getElementById('chat-merc-input');
            const texto = (inp?.value || '').trim();
            if (!texto) return;
            try {
                const r = await fetch('/mercado/mensajes/enviar', {
                    method: 'POST',
                    headers: { 'X-CSRF-Token': CSRF_TOKEN, 'Content-Type': 'application/json' },
                    body: JSON.stringify({ anuncio_id: chatActual.anuncioId, destinatario_id: chatActual.otroId, texto })
                });
                if (!r.ok) {
                    return mostrarToast(r.status === 429 ? 'Demasiados mensajes. Espera un momento.' : 'No se pudo enviar el mensaje', 'err');
                }
            } catch (_) {
                return mostrarToast('Sin conexión. El mensaje no se envió.', 'err');
            }
            if (inp.value.trim() === texto) inp.value = '';
            await refrescarHiloChat(true);
        }
        
           // --- COMUNIDAD, FORO Y SUBTABS ADMIN ---
        function activarSubtabComunidad(tab, btn) {
            const objetivo = btn || document.getElementById(`btn-subtab-${tab}`);
            _pintarSubtabs('.subtab-comunidad', objetivo, 'subtab-comunidad flex-1 py-2 px-3 rounded-xl text-xs');
            document.getElementById('panel-comunidad-diagnostico')?.classList.toggle('hidden', tab !== 'diagnostico');
            document.getElementById('panel-comunidad-talleres')?.classList.toggle('hidden', tab !== 'talleres');
        }

        function filtrarForoDiagnostico() {
            const q = (document.getElementById('filtro-foro-texto')?.value || '').trim().toLowerCase();
            document.querySelectorAll('.card-foro').forEach(c => {
                c.classList.toggle('hidden', q && !(c.dataset.texto || '').toLowerCase().includes(q));
            });
        }

        function filtrarTalleresZona() {
            const q = (document.getElementById('filtro-talleres-zona')?.value || '').trim().toLowerCase();
            document.querySelectorAll('.card-taller').forEach(c => {
                c.classList.toggle('hidden', q && !(c.dataset.texto || '').toLowerCase().includes(q));
            });
        }

        function activarSubtabAdmin(tab, btn) {
            _pintarSubtabs('.subtab-admin', btn, 'subtab-admin flex-1 py-2 px-2 rounded-xl text-xs inline-flex items-center justify-center gap-1');
            document.getElementById('panel-admin-directorio')?.classList.toggle('hidden', tab !== 'directorio');
            document.getElementById('panel-admin-bitacora')?.classList.toggle('hidden', tab !== 'bitacora');
            document.getElementById('panel-admin-analytics')?.classList.toggle('hidden', tab !== 'analytics');
            if (tab === 'analytics') cargarDashboardAnalytics(rangoBiActual);
        }

        async function cargarDashboardAnalytics(rango = '30d', btn = null) {
            window.rangoBiActual = rango;
            if (!ES_ADMIN) return;
            if (btn) {
                document.querySelectorAll('.btn-rango-bi').forEach(b => {
                    b.className = 'btn-rango-bi px-3 py-1.5 rounded-lg text-xs font-bold text-slate-600';
                });
                btn.className = 'btn-rango-bi px-3 py-1.5 rounded-lg text-xs font-extrabold bg-blue-600 text-white shadow-sm';
            }
            try {
                const r = await fetch(`/api/analytics/dashboard?rango=${encodeURIComponent(rango)}`);
                const d = await r.json();
                if (!d.ok) return;

                document.getElementById('bi-online-total').textContent = d.online_total || 0;
                const roles = d.online_roles || {};
                document.getElementById('bi-online-roles').textContent =
                    `Talleres: ${roles.Mecanico || 0} • Socios: ${roles.Vendedor || 0} • Público: ${(roles.Publico_General || 0) + (roles.Publico || 0)}`;

                const mins = Math.floor((d.tiempo_promedio_seg || 0) / 60);
                const segs = (d.tiempo_promedio_seg || 0) % 60;
                document.getElementById('bi-tiempo-prom').textContent = `${mins}m ${segs}s`;
                document.getElementById('bi-sesiones-count').textContent = `${d.sesiones_periodo || 0} sesiones en periodo`;

                document.getElementById('bi-ingresos').textContent = `$${Number(d.ingresos_brutos || 0).toLocaleString('es-MX', { minimumFractionDigits: 2 })}`;
                document.getElementById('bi-ventas-count').textContent = `${d.ventas_count || 0} ventas completadas`;
                document.getElementById('bi-ganancia').textContent = `$${Number(d.ganancia_neta || 0).toLocaleString('es-MX', { minimumFractionDigits: 2 })}`;

                // Gráfica de barras diaria
                const graf = document.getElementById('bi-grafica-barras');
                const serie = d.serie_diaria || [];
                const maxVal = Math.max(1, ...serie.map(x => x.ingresos || 0));
                graf.innerHTML = serie.length ? serie.map(s => {
                    const hIng = Math.max(8, Math.round(((s.ingresos || 0) / maxVal) * 120));
                    const hGan = Math.max(4, Math.round(((s.ganancia || 0) / maxVal) * 120));
                    return `
                        <div class="flex-1 min-w-[38px] flex flex-col items-center gap-1">
                            <div class="w-full flex items-end justify-center gap-1 h-32">
                                <div style="height:${hIng}px" class="w-3 bg-blue-600 rounded-t" title="Ingreso: $${s.ingresos}"></div>
                                <div style="height:${hGan}px" class="w-3 bg-emerald-500 rounded-t" title="Ganancia: $${s.ganancia}"></div>
                            </div>
                            <span class="text-[10px] font-bold text-slate-500 tabular-nums">${escaparHTML(s.fecha)}</span>
                        </div>
                    `;
                }).join('') : '<p class="text-xs text-slate-400 m-auto">Sin ventas registradas en este periodo</p>';

                const renderLista = (elId, items, txtKey, valKey, badgeCls) => {
                    const el = document.getElementById(elId);
                    if (!el) return;
                    el.innerHTML = (items && items.length) ? items.map(it => `
                        <div class="flex justify-between items-center bg-slate-50 px-3 py-2 rounded-xl border border-slate-200/80">
                            <span class="font-bold text-slate-800 truncate pr-2">${escaparHTML(it[txtKey])}</span>
                            <span class="text-[11px] font-black px-2 py-0.5 rounded-lg shrink-0 ${badgeCls}">${escaparHTML(it[valKey])}</span>
                        </div>
                    `).join('') : '<p class="text-[11px] text-slate-400 italic">Sin datos suficientes aún</p>';
                };

                renderLista('bi-top-buscados', (d.top_buscados || []).map(x => ({ q: x.consulta, n: `${x.total} búsq.` })), 'q', 'n', 'bg-blue-100 text-blue-800');
                renderLista('bi-top-oportunidades', (d.top_oportunidades || []).map(x => ({ q: x.consulta, n: `${x.total} sin stock` })), 'q', 'n', 'bg-amber-200 text-amber-950');
                renderLista('bi-top-vendidos', (d.top_vendidos || []).map(x => ({ p: x.pieza, v: `${x.ventas} uds` })), 'p', 'v', 'bg-emerald-100 text-emerald-800');
                renderLista('bi-menos-vendidos', (d.menos_vendidos || []).map(x => ({ p: `${x.sku} • ${x.pieza}`, d: `${x.dias} días` })), 'p', 'd', 'bg-red-100 text-red-800');
            } catch (_) {}
        }

        function filtrarUsuariosAdmin() {
            const q = (document.getElementById('filtro-usuarios-admin')?.value || '').trim().toLowerCase();
            document.querySelectorAll('.card-usuario-admin').forEach(c => {
                c.classList.toggle('hidden', q && !(c.dataset.texto || '').toLowerCase().includes(q));
            });
        }

        function filtrarBitacoraAdmin() {
            const q = (document.getElementById('filtro-bitacora')?.value || '').trim().toLowerCase();
            document.querySelectorAll('.item-bitacora').forEach(c => {
                c.classList.toggle('hidden', q && !(c.dataset.texto || '').toLowerCase().includes(q));
            });
        }

        // --- ALTA RÁPIDA PRO: SKU INTELIGENTE, MULTI-APLICACIÓN Y MARGEN EN VIVO ---
        let aplicacionesVehicularesAlta = [];

        function poblarDatalistSKUs() {
            const dl = document.getElementById('datalist-skus-existentes');
            if (!dl) return;
            const vistos = new Map();
            PRODUCTOS_LISTA.forEach(p => {
                if (p.sku && !vistos.has(p.sku)) vistos.set(p.sku, p);
            });
            dl.innerHTML = Array.from(vistos.entries()).map(([sku, p]) =>
                `<option value="${escaparHTML(sku)}">${escaparHTML(p.nombre_refaccion)} (${escaparHTML(p.marca)} ${escaparHTML(p.modelo)})</option>`
            ).join('');
        }

        function generarSKUAutomatico() {
            const cat = (document.getElementById('alta-categoria')?.value || 'GEN').normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[^A-Za-z]/g, '').slice(0, 3).toUpperCase() || 'GEN';
            const app0 = aplicacionesVehicularesAlta[0];
            const marcaRaw = app0 ? app0.marca : (document.getElementById('form-marca')?.value || 'UNIV');
            const marc = marcaRaw.normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[^A-Za-z]/g, '').slice(0, 4).toUpperCase() || 'UNIV';
            const piezaRaw = document.getElementById('alta-nombre-pieza')?.value || 'PZA';
            const piez = piezaRaw.normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[^A-Za-z]/g, '').slice(0, 3).toUpperCase() || 'PZA';
            const prefijo = `${cat}-${marc}-${piez}`;
            const existentes = new Set(PRODUCTOS_LISTA.map(p => (p.sku || '').toUpperCase()).filter(s => s.startsWith(prefijo)));
            let num = 1;
            while (existentes.has(`${prefijo}-${String(num).padStart(2, '0')}`)) num++;
            const skuNuevo = `${prefijo}-${String(num).padStart(2, '0')}`;
            const inp = document.getElementById('alta-sku-input');
            if (inp) inp.value = skuNuevo;
            document.getElementById('alta-sku-hidden').value = skuNuevo;
            const fb = document.getElementById('alta-sku-feedback');
            if (fb) fb.textContent = `SKU generado: ${skuNuevo} (se agrupará bajo este código con su propio #ID).`;
        }

        function sugerirSKUSiVacio() {
            const inp = document.getElementById('alta-sku-input');
            if (inp && !inp.dataset.manual) generarSKUAutomatico();
        }

        function autocompletarPorSKU(val) {
            const sku = (val || '').trim().toUpperCase();
            const inp = document.getElementById('alta-sku-input');
            if (inp) inp.dataset.manual = sku ? '1' : '';
            document.getElementById('alta-sku-hidden').value = sku;
            const fb = document.getElementById('alta-sku-feedback');
            if (!sku) return;

            const match = PRODUCTOS_LISTA.find(p => (p.sku || '').toUpperCase() === sku);
            if (!match) {
                if (fb) fb.textContent = `SKU nuevo (${sku}): al guardar quedará disponible para futuras piezas iguales.`;
                return;
            }
            document.getElementById('alta-categoria').value = match.categoria;
            document.getElementById('alta-nombre-pieza').value = match.nombre_refaccion;
            document.getElementById('alta-precio-sugerido').value = match.precio_publico_original || match.precio_sugerido;

            aplicacionesVehicularesAlta = [];
            const numsBase = (match.ano_grupo || '').match(/\d{4}/g) || [];
            if (match.marca && match.marca.toLowerCase() !== 'universal') {
                aplicacionesVehicularesAlta.push({
                    marca: match.marca,
                    modelo: match.modelo,
                    inicio: numsBase[0] || match.ano_grupo,
                    fin: numsBase[1] || numsBase[0] || match.ano_grupo
                });
            }
            if (match.compatibilidad && match.compatibilidad.startsWith('[')) {
                try {
                    JSON.parse(match.compatibilidad).forEach(item => aplicacionesVehicularesAlta.push(item));
                } catch (_) {}
            }
            renderizarAplicacionesAlta();
            recalcularMargenAlta();
            if (fb) fb.textContent = `Ficha cargada desde SKU ${sku}. Asigna ahora el Dueño, Ubicación y Costo.`;
        }

        function agregarAplicacionVehicular() {
            const marca = document.getElementById('form-marca')?.value || '';
            const modelo = document.getElementById('form-modelo')?.value || '';
            const ini = document.getElementById('form-ano-inicio')?.value || '';
            const fin = document.getElementById('form-ano-fin')?.value || '';
            if (!marca || !modelo || !ini || !fin) {
                mostrarToast('Selecciona Marca, Modelo y Años primero', 'err');
                return;
            }
            const a = Math.min(parseInt(ini, 10), parseInt(fin, 10));
            const b = Math.max(parseInt(ini, 10), parseInt(fin, 10));
            const existe = aplicacionesVehicularesAlta.some(x => x.marca === marca && x.modelo === modelo && String(x.inicio) === String(a) && String(x.fin) === String(b));
            if (!existe) {
                aplicacionesVehicularesAlta.push({ marca, modelo, inicio: a, fin: b });
                renderizarAplicacionesAlta();
                sugerirSKUSiVacio();
            }
        }

        function renderizarAplicacionesAlta() {
            const cont = document.getElementById('lista-tags-compat');
            if (!cont) return;
            cont.innerHTML = aplicacionesVehicularesAlta.length
                ? aplicacionesVehicularesAlta.map((app, idx) => {
                    const rango = String(app.inicio) === String(app.fin) ? `${app.inicio}` : `${app.inicio}-${app.fin}`;
                    return `<span class="bg-slate-900 text-white text-[11px] font-extrabold px-2.5 py-1 rounded-lg inline-flex items-center gap-1.5">${idx === 0 ? '<span class="text-orange-400">★</span>' : ''}${escaparHTML(app.marca)} ${escaparHTML(app.modelo)} (${rango}) <button type="button" onclick="aplicacionesVehicularesAlta.splice(${idx}, 1); renderizarAplicacionesAlta();" class="text-red-400 font-black ml-0.5">&times;</button></span>`;
                }).join('')
                : '<span class="text-[11px] text-slate-400">Sin aplicaciones agregadas todavía.</span>';
        }

        function togglePiezaGenerica(esGenerica) {
            document.getElementById('bloque-vehiculo-base')?.classList.toggle('hidden', esGenerica);
            document.getElementById('bloque-medida-generica')?.classList.toggle('hidden', !esGenerica);
        }

        function recalcularMargenAlta() {
            const costo = parseFloat(document.getElementById('alta-precio-real')?.value || '0') || 0;
            const pub = parseFloat(document.getElementById('alta-precio-sugerido')?.value || '0') || 0;
            const info = document.getElementById('alta-margen-info');
            if (!info) return;
            const gan = pub - costo;
            const pct = costo > 0 ? Math.round((gan / costo) * 100) : 0;
            info.textContent = `Ganancia neta: $${gan.toLocaleString('es-MX', { minimumFractionDigits: 2 })} (${pct}%)`;
            info.className = gan >= 0 ? 'font-extrabold text-emerald-900' : 'font-extrabold text-red-700';
        }

        function aplicarMargenAlta(factor) {
            const costo = parseFloat(document.getElementById('alta-precio-real')?.value || '0') || 0;
            if (costo <= 0) { mostrarToast('Ingresa primero el Costo Dueño', 'err'); return; }
            document.getElementById('alta-precio-sugerido').value = Math.ceil(costo * factor);
            recalcularMargenAlta();
        }

        function prepararEnvioAltaPro(e) {
            const esGen = Boolean(document.getElementById('check-pieza-generica')?.checked);
            document.getElementById('alta-sku-hidden').value = (document.getElementById('alta-sku-input')?.value || '').trim().toUpperCase();
            if (esGen) {
                document.getElementById('form-marca-hidden').value = 'Universal';
                document.getElementById('form-modelo-hidden').value = 'Multimarca';
                document.getElementById('form-ano-grupo').value = 'Todos';
                document.getElementById('input-compat-final').value = (document.getElementById('input-medida-generica')?.value || '').trim();
                return;
            }
            if (!aplicacionesVehicularesAlta.length) {
                agregarAplicacionVehicular();
            }
            if (!aplicacionesVehicularesAlta.length) {
                e.preventDefault();
                mostrarToast('Agrega al menos un vehículo compatible', 'err');
                return;
            }
            const base = aplicacionesVehicularesAlta[0];
            document.getElementById('form-marca-hidden').value = base.marca;
            document.getElementById('form-modelo-hidden').value = base.modelo;
            document.getElementById('form-ano-grupo').value = String(base.inicio) === String(base.fin) ? String(base.inicio) : `${base.inicio} - ${base.fin}`;
            const extras = aplicacionesVehicularesAlta.slice(1);
            document.getElementById('input-compat-final').value = extras.length ? JSON.stringify(extras) : '';
        }

        function sincronizarRangoAnosAlta(e) {
            if (e?.target.id === 'form-ano-fin') return;
            const inicio = document.getElementById('form-ano-inicio');
            const fin = document.getElementById('form-ano-fin');
            if (inicio && fin) fin.value = inicio.value;
        }

             // --- COMPRESOR SECUENCIAL DE IMÁGENES Y ARCHIVOS DE PROCEDENCIA ---
        function comprimirImagenDataURL(file, maxAncho = 800, calidad = 0.72) {
            return new Promise((resolve) => {
                const reader = new FileReader();
                reader.onload = (ev) => {
                    const img = new Image();
                    img.onload = () => {
                        let w = img.width, h = img.height;
                        if (w > maxAncho) { h = Math.round((h * maxAncho) / w); w = maxAncho; }
                        const canvas = document.createElement('canvas');
                        canvas.width = w;
                        canvas.height = h;
                        canvas.getContext('2d').drawImage(img, 0, 0, w, h);
                        const salida = canvas.toDataURL('image/webp', calidad);
                        canvas.width = canvas.height = 0;
                        resolve(salida);
                    };
                    img.onerror = () => resolve(null);
                    img.src = ev.target.result;
                };
                reader.onerror = () => resolve(null);
                reader.readAsDataURL(file);
            });
        }

        function conectarInputFotos(inputFileId, inputHiddenId, labelContadorId, maxFotos) {
            const inp = document.getElementById(inputFileId);
            const hid = document.getElementById(inputHiddenId);
            const lbl = document.getElementById(labelContadorId);
            if (!inp || !hid) return;

            inp.addEventListener('change', async () => {
                const archivos = Array.from(inp.files || []);
                inp.value = '';
                for (const [i, archivo] of archivos.entries()) {
                    if (lbl) lbl.textContent = `Optimizando foto ${i + 1} de ${archivos.length}...`;
                    const b64 = await comprimirImagenDataURL(archivo);
                    const actuales = hid.value ? JSON.parse(hid.value) : [];
                    if (b64 && actuales.length < maxFotos) hid.value = JSON.stringify([...actuales, b64]);
                }
                pintarFotos(hid, lbl, maxFotos);
            });
        }

        function pintarFotos(hid, lbl, maxFotos) {
            if (!lbl) return;
            const fotos = hid.value ? JSON.parse(hid.value) : [];
            lbl.textContent = fotos.length ? `${fotos.length} / ${maxFotos} fotos listas` : '';
            let vista = lbl.nextElementSibling;
            if (!vista?.classList.contains('vista-fotos')) {
                vista = document.createElement('div');
                vista.className = 'vista-fotos flex flex-wrap gap-1.5 mt-1';
                lbl.after(vista);
            }
            vista.innerHTML = fotos.map((f, i) => `<button type="button" data-quitar="${i}" aria-label="Quitar foto" class="relative"><img src="${f}" alt="" class="w-14 h-14 rounded-lg object-cover border"><span class="absolute top-0 right-0 bg-red-600 text-white rounded-full w-5 h-5 text-xs font-black">&times;</span></button>`).join('');
            vista.onclick = (e) => {
                const boton = e.target.closest('[data-quitar]');
                if (!boton) return;
                const resto = JSON.parse(hid.value);
                resto.splice(Number(boton.dataset.quitar), 1);
                hid.value = resto.length ? JSON.stringify(resto) : '';
                pintarFotos(hid, lbl, maxFotos);
            };
        }

        function conectarInputArchivoProcedencia(inputFileId, inputHiddenId, labelStatusId) {
            const inp = document.getElementById(inputFileId);
            const hid = document.getElementById(inputHiddenId);
            const lbl = document.getElementById(labelStatusId);
            if (!inp || !hid) return;

            inp.addEventListener('change', async () => {
                const file = inp.files?.[0];
                if (!file) return;
                if (file.type.startsWith('image/')) {
                    if (lbl) lbl.textContent = '⏳ Optimizando imagen de factura...';
                    const b64 = await comprimirImagenDataURL(file, 1400, 0.85);
                    hid.value = b64 || '';
                    if (lbl) lbl.textContent = b64 ? '✅ Imagen de respaldo lista' : '⚠️ Error al procesar imagen';
                } else if (file.type === 'application/pdf') {
                    if (file.size > 5 * 1024 * 1024) {
                        if (lbl) lbl.textContent = '⚠️ El PDF supera 5 MB';
                        inp.value = '';
                        return;
                    }
                    const reader = new FileReader();
                    reader.onload = (ev) => {
                        hid.value = ev.target.result;
                        if (lbl) lbl.textContent = `✅ PDF listo (${file.name})`;
                    };
                    reader.readAsDataURL(file);
                }
            });
        }

        // --- CONTADOR REGRESIVO EN VIVO PARA SUBASTAS 24H ---
        function actualizarCountdownsSubastas() {
            const ahora = Date.now();
            document.querySelectorAll('.countdown-subasta').forEach(el => {
                const finStr = el.dataset.fin;
                if (!finStr) return;
                const diff = new Date(finStr).getTime() - ahora;
                if (diff <= 0) {
                    el.textContent = 'Finalizada';
                    return;
                }
                const hrs = Math.floor(diff / 3600000);
                const mins = Math.floor((diff % 3600000) / 60000);
                const segs = Math.floor((diff % 60000) / 1000);
                el.textContent = `${String(hrs).padStart(2, '0')}h ${String(mins).padStart(2, '0')}m ${String(segs).padStart(2, '0')}s`;
            });
        }
        function cambiarTabLegal(tab, btn) {
            document.querySelectorAll('.doc-legal').forEach(el => el.classList.add('hidden'));
            document.getElementById('legal-' + tab)?.classList.remove('hidden');
            document.querySelectorAll('.tab-legal').forEach(b => {
                b.classList.remove('bg-blue-600', 'text-white', 'font-extrabold');
                b.classList.add('bg-white', 'text-slate-700', 'font-bold');
            });
            const activo = btn || document.querySelector(`.tab-legal[onclick*="'${tab}'"]`);
            if (activo) {
                activo.classList.remove('bg-white', 'text-slate-700', 'font-bold');
                activo.classList.add('bg-blue-600', 'text-white', 'font-extrabold');
            }
        }
        function solicitarRecuperacionWhatsApp() {
            const usr = (document.getElementById('input-user-login')?.value || '').trim();
            const txtUsr = usr ? `Mi usuario es: @${usr}` : 'Te paso mi nombre y número registrado';
            const msg = `Hola AutoStock Mayab Cancún, olvidé mi contraseña y necesito una clave temporal. ${txtUsr}`;
            window.open(`https://wa.me/${WHATSAPP_MOSTRADOR}?text=${encodeURIComponent(msg)}`, '_blank');
                }
                function solicitarPlanWhatsApp(nombrePlan, precioPlan) {
            const usrTxt = USUARIO_ID ? `ID #${USUARIO_ID}` : 'Cuenta Nueva';
            const tallerTxt = NOMBRE_TALLER && NOMBRE_TALLER !== 'AutoStock Mayab' ? ` (${NOMBRE_TALLER})` : '';
            const msg = `Hola AutoStock Mayab Cancún, quiero activar la licencia *${nombrePlan}* (${precioPlan}) para mi cuenta ${usrTxt}${tallerTxt}. ¿Me compartes los datos para transferir?`;
            window.open(`https://wa.me/${WHATSAPP_MOSTRADOR}?text=${encodeURIComponent(msg)}`, '_blank');
        }
        let firmaModificada = false;

        const trazosRecepcion = [];

        function marcarFirma(capturada) {
            firmaModificada = capturada;
            const badge = document.getElementById('badge-firma');
            badge?.classList.toggle('hidden', !capturada);
            badge?.classList.toggle('inline-flex', capturada);
            if (!capturada) {
                const oculto = document.getElementById('rec-firma-hidden');
                if (oculto) oculto.value = '';
            }
        }

        function iniciarFirmaRecepcion() {
            const canvas = document.getElementById('canvas-firma-recepcion');
            if (!canvas) return;
            const ctx = canvas.getContext('2d');
            let dibujando = false;
            const posicion = (e) => {
                const r = canvas.getBoundingClientRect();
                return { x: (e.clientX - r.left) * (canvas.width / r.width), y: (e.clientY - r.top) * (canvas.height / r.height) };
            };
            canvas.addEventListener('pointerdown', (e) => {
                if (ajustarCanvas(canvas, 3.2)) trazosRecepcion.length = 0;
                trazosRecepcion.push({ imagen: ctx.getImageData(0, 0, canvas.width, canvas.height), firmada: firmaModificada });
                if (trazosRecepcion.length > 20) trazosRecepcion.shift();
                dibujando = true;
                marcarFirma(true);
                const p = posicion(e);
                ctx.beginPath();
                ctx.moveTo(p.x, p.y);
                ctx.lineTo(p.x + 0.1, p.y);
                ctx.stroke();
            });
            canvas.addEventListener('pointermove', (e) => {
                if (!dibujando) return;
                const p = posicion(e);
                ctx.lineTo(p.x, p.y);
                ctx.stroke();
            });
            window.addEventListener('pointerup', () => { dibujando = false; });
        }

        function deshacerTrazoRecepcion() {
            const previo = trazosRecepcion.pop();
            if (!previo) return;
            document.getElementById('canvas-firma-recepcion').getContext('2d').putImageData(previo.imagen, 0, 0);
            marcarFirma(previo.firmada);
        }

        function limpiarFirmaRecepcion() {
            const canvas = document.getElementById('canvas-firma-recepcion');
            if (!canvas) return;
            canvas.getContext('2d').clearRect(0, 0, canvas.width, canvas.height);
            trazosRecepcion.length = 0;
            marcarFirma(false);
        }













        // --- INICIALIZACIÓN GENERAL ---
            document.addEventListener('DOMContentLoaded', async () => {
            if (window.lucide) lucide.createIcons();

            try {
                const resVeh = await fetch('/api/vehiculos.json');
                if (resVeh.ok) {
                    const dataVeh = await resVeh.json();
                    VEHICULOS = dataVeh.vehiculos || {};
                    RANGOS_MODELOS = dataVeh.rangos || {};
                }
            } catch (_) {}

            // Selectores principales de búsqueda
            const fMarca = document.getElementById('filtro-marca');
            const fModelo = document.getElementById('filtro-modelo');
            const fAno = document.getElementById('filtro-ano');
            poblarSelectMarcas(fMarca, 'Todas');
            fMarca?.addEventListener('change', () => {
                poblarSelectModelos(fModelo, fMarca.value, 'Todos');
                poblarSelectAnos(fAno, '', '', '--');
                filtrarProductos();
            });
            fModelo?.addEventListener('change', () => {
                poblarSelectAnos(fAno, fMarca.value, fModelo.value, 'Todos');
                filtrarProductos();
            });
            fAno?.addEventListener('change', filtrarProductos);

            // Selectores de Mi Garaje
            const gMarca = document.getElementById('garaje-marca');
            const gModelo = document.getElementById('garaje-modelo');
            const gAno = document.getElementById('garaje-ano');
            poblarSelectMarcas(gMarca, 'Marca...');
            gMarca?.addEventListener('change', () => {
                poblarSelectModelos(gModelo, gMarca.value, 'Modelo...');
                poblarSelectAnos(gAno, '', '', 'Año...');
            });
            gModelo?.addEventListener('change', () => {
                poblarSelectAnos(gAno, gMarca.value, gModelo.value, 'Año...');
            });

            // Selectores de Alta Rápida Admin
            const aMarca = document.getElementById('form-marca');
            const aModelo = document.getElementById('form-modelo');
            const aIni = document.getElementById('form-ano-inicio');
            const aFin = document.getElementById('form-ano-fin');
            poblarSelectMarcas(aMarca, 'Selecciona marca...');
            aMarca?.addEventListener('change', () => {
                poblarSelectModelos(aModelo, aMarca.value, 'Selecciona modelo...');
            });
            aModelo?.addEventListener('change', () => {
                const anos = obtenerAnosDeModelo(aMarca.value, aModelo.value);
                if (aIni && aFin) {
                    aIni.innerHTML = anos.map(y => `<option value="${y}">${y}</option>`).join('');
                    aFin.innerHTML = anos.map(y => `<option value="${y}">${y}</option>`).join('');
                    sincronizarRangoAnosAlta();
                }
            });
            aIni?.addEventListener('change', sincronizarRangoAnosAlta);
            aFin?.addEventListener('change', sincronizarRangoAnosAlta);

            // Compresores de fotos y documentos
            conectarInputFotos('foto-camara', 'url_imagen_string', 'contador-fotos-pieza', 6);
            conectarInputFotos('foto-mercado', 'url_imagen_mercado', 'contador-fotos-mercado', 10);
            conectarInputFotos('cam-mercado', 'url_imagen_mercado', 'contador-fotos-mercado', 10);
            conectarInputFotos('edit-merc-fotos-file', 'edit-merc-nuevas-fotos', 'edit-merc-contador-fotos', 10);
            conectarInputFotos('edit-merc-cam', 'edit-merc-nuevas-fotos', 'edit-merc-contador-fotos', 10);
            conectarInputArchivoProcedencia('foto-urgente-file', 'url_imagen_urgente', 'status-foto-urgente');
            conectarInputArchivoProcedencia('cam-urgente-file', 'url_imagen_urgente', 'status-foto-urgente');
            conectarInputFotos('edit-nuevas-fotos-file', 'edit-nuevas-fotos-hidden', 'edit-contador-nuevas', 6);
            conectarInputFotos('edit-cam-nuevas-fotos', 'edit-nuevas-fotos-hidden', 'edit-contador-nuevas', 6);
            conectarInputArchivoProcedencia('alta-procedencia-file', 'alta-procedencia-hidden', 'alta-procedencia-status');
            conectarInputArchivoProcedencia('alta-procedencia-cam', 'alta-procedencia-hidden', 'alta-procedencia-status');
            conectarInputArchivoProcedencia('edit-procedencia-file', 'edit-procedencia-hidden', 'edit-procedencia-status');
            conectarInputArchivoProcedencia('edit-procedencia-cam', 'edit-procedencia-hidden', 'edit-procedencia-status');
            conectarInputArchivoProcedencia('file-logo-taller', 'input-logo-taller-hidden', 'status-logo-taller');
            conectarInputArchivoProcedencia('cam-logo-taller', 'input-logo-taller-hidden', 'status-logo-taller');
            ['file-avatar-perfil', 'cam-avatar-perfil'].forEach((id) => {
                const campo = document.getElementById(id);
                campo?.addEventListener('change', async () => {
                    const f = campo.files?.[0];
                    if (!f) return;
                    mostrarToast('Subiendo foto de perfil...');
                    const b64 = await comprimirImagenDataURL(f, 500, 0.82);
                    if (b64) {
                        document.getElementById('input-avatar-hidden').value = b64;
                        document.getElementById('form-avatar-perfil').submit();
                    }
                });
            });

            // Restaurar pestaña si viene en URL (?tab=mercado&sub=busco)
            const params = new URLSearchParams(window.location.search);
            const tabUrl = params.get('tab');
            const subUrl = params.get('sub');
            if (tabUrl && document.getElementById('vista-' + tabUrl)) {
                cambiarVista(tabUrl, true);
                if (tabUrl === 'mercado' && subUrl) activarSubtabMercado(subUrl);
                if (tabUrl === 'afiliados' && subUrl === 'bitacora') activarSubtabAdmin('bitacora', document.querySelectorAll('.subtab-admin')[1]);
            }
            iniciarFirmaRecepcion();
            const piezaUrl = params.get('pieza');
            if (piezaUrl && PRODUCTOS_MAP[piezaUrl]) abrirDetallePieza(piezaUrl);
            actualizarPillGaraje();
            actualizarBadges();
            aplicarModoClienteVisual();
            activarSpinnersFormularios();
            renderizarMercadoLocal();
                        if (USUARIO_ID) cargarBandejaMercado();
            actualizarCountdownsSubastas();
            setInterval(actualizarCountdownsSubastas, 1000);
            setInterval(() => {
                const modalChat = document.getElementById('modal-chat-mercado');
                if (modalChat && !modalChat.classList.contains('hidden') && !document.hidden) refrescarHiloChat(true);
            }, 6000);
            window.addEventListener('pageshow', (e) => {
                if (e.persisted) window.location.reload();
            });
            filtrarProductos();
            document.addEventListener('keydown', (e) => {
                const tag = (document.activeElement?.tagName || '').toLowerCase();
                const escribiendo = ['input', 'textarea', 'select'].includes(tag);
                if (e.key === 'Escape' && pilaModales.length > 0) {
                    cerrarModalActivo();
                } else if (((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') || (e.key === '/' && !escribiendo)) {
                    e.preventDefault();
                    if (vistaActual !== 'inicio') cambiarVista('inicio');
                    const busq = document.getElementById('buscador-principal');
                    busq?.focus();
                    busq?.select();
                }
            });
            poblarDatalistSKUs();
            const tokenBi = localStorage.getItem('autostock_bi_token') || (Math.random().toString(36).slice(2) + Date.now().toString(36));
            localStorage.setItem('autostock_bi_token', tokenBi);
            const enviarPingBi = () => {
                fetch('/api/analytics/ping', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ token: tokenBi, vista: vistaActual })
                }).catch(() => {});
            };
            enviarPingBi();
            setInterval(enviarPingBi, 40000);
            window.rangoBiActual = '30d';
            window.exportarArchivoBI = (tipo) => window.open(`/api/analytics/exportar/${tipo}?rango=${rangoBiActual}`, '_blank');

            window.activarSubtabSuite = (sub) => {
                document.querySelectorAll('.suite-panel').forEach(p => p.classList.add('hidden'));
                document.getElementById(`suite-panel-${sub}`)?.classList.remove('hidden');
                document.querySelectorAll('.subtab-suite').forEach(b => {
                    b.classList.toggle('activo', b.dataset.sub === sub);
                });
                if (sub === 'diagramas') window.Boveda.cargar();
                else window.Boveda.cerrar();
            };

            window.abrirModalTicketQR = (id, folio, token, veh, placas) => {
                document.getElementById('qr-modal-folio').textContent = folio;
                document.getElementById('qr-modal-vehiculo').textContent = `${veh} ${placas ? '• ' + placas : ''}`;
                document.getElementById('qr-modal-token').textContent = `Código: ${token}`;
                document.getElementById('qr-modal-img').src = `/suite/recepcion/${id}/qr.png`;
                document.getElementById('modal-ticket-qr').classList.remove('hidden');
            };
            const qrCreado = new URLSearchParams(window.location.search).get('qr_creado');
            if (qrCreado) document.querySelector(`[data-token="${CSS.escape(qrCreado)}"]`)?.click();

            let ITEMS_COTIZ = [];
            window.ITEMS_COTIZ = ITEMS_COTIZ; // lo usan los controles de cada partida
            window.agregarConceptoExtraCotiz = () => {
                const desc = (document.getElementById('cotiz-extra-desc')?.value || '').trim();
                const cant = Math.max(1, parseInt(document.getElementById('cotiz-extra-cant')?.value || '1', 10));
                const pu = parseFloat(document.getElementById('cotiz-extra-monto')?.value || '0');
                if (!desc || isNaN(pu) || pu < 0) return mostrarToast('Completa descripción y precio', 'err');
                ITEMS_COTIZ.push({ descripcion: desc, cantidad: cant, precio_unitario: pu });
                document.getElementById('cotiz-extra-desc').value = '';
                document.getElementById('cotiz-extra-monto').value = '';
                renderizarCotizador();
            };

            const pintarTotalesCotiz = () => {
                const sub = ITEMS_COTIZ.reduce((s, it) => s + Math.round(it.precio_unitario * 100) * it.cantidad, 0);
                const desc = Math.min(sub, Math.round((+document.getElementById('cotiz-descuento')?.value || 0) * 100));
                const tot = document.getElementById('cotiz-iva')?.checked ? Math.round((sub - desc) * 1.16) : (sub - desc);
                const iva = tot - (sub - desc);
                [['cotiz-subtotal', sub], ['cotiz-desc-display', desc], ['cotiz-iva-display', iva]].forEach(([id, v]) => {
                    const el = document.getElementById(id);
                    if (el) el.textContent = `$${(v / 100).toLocaleString('es-MX', { minimumFractionDigits: 2 })}`;
                });
                const disp = document.getElementById('cotiz-total-display');
                if (disp) disp.textContent = `$${(tot / 100).toLocaleString('es-MX', { minimumFractionDigits: 2 })} MXN`;
            };
            window.editarItemCotiz = (i, campo, control) => {
                const it = ITEMS_COTIZ[i];
                if (campo === 'descripcion') it.descripcion = control.value.trim() || 'Concepto';
                else it[campo] = Math.max(campo === 'cantidad' ? 1 : 0, +control.value || 0);
                control.closest('[data-fila]').querySelector('[data-importe]').textContent = `$${(Math.round(it.precio_unitario * 100) * it.cantidad / 100).toLocaleString('es-MX', { minimumFractionDigits: 2 })}`;
                pintarTotalesCotiz();
            };
            window.renderizarCotizador = () => {
                const cont = document.getElementById('cotiz-lista-items');
                if (!cont) return;
                const campo = 'w-full bg-slate-950 text-white border border-slate-700 p-2 rounded-lg text-xs font-bold';
                const filas = ITEMS_COTIZ.map((it, i) => `
                    <div data-fila class="grid grid-cols-12 gap-2 items-center bg-slate-900/90 text-white p-2 rounded-xl border border-slate-700 text-xs">
                        <input type="text" maxlength="200" aria-label="Concepto" value="${escaparHTML(it.descripcion)}" oninput="editarItemCotiz(${i},'descripcion',this)" class="col-span-12 sm:col-span-5 ${campo}">
                        <input type="number" min="1" aria-label="Cantidad" value="${it.cantidad}" oninput="editarItemCotiz(${i},'cantidad',this)" class="col-span-3 sm:col-span-2 ${campo}">
                        <input type="number" min="0" step="0.01" aria-label="Precio unitario" value="${it.precio_unitario}" oninput="editarItemCotiz(${i},'precio_unitario',this)" class="col-span-4 sm:col-span-2 ${campo}">
                        <span data-importe class="col-span-3 sm:col-span-2 text-right font-black">$${(Math.round(it.precio_unitario * 100) * it.cantidad / 100).toLocaleString('es-MX', { minimumFractionDigits: 2 })}</span>
                        <button type="button" aria-label="Quitar concepto" onclick="ITEMS_COTIZ.splice(${i},1);renderizarCotizador()" class="col-span-2 sm:col-span-1 h-10 rounded-lg bg-red-600 text-white text-lg font-black">&times;</button>
                    </div>`).join('');
                cont.innerHTML = ITEMS_COTIZ.length
                    ? `<div class="hidden sm:grid grid-cols-12 gap-2 px-2 text-[10px] font-extrabold uppercase text-slate-400"><span class="col-span-5">Concepto</span><span class="col-span-2">Cant.</span><span class="col-span-2">P. Unit.</span><span class="col-span-2 text-right">Importe</span><span class="col-span-1 text-center">Quitar</span></div>${filas}`
                    : '<p class="text-center text-xs text-slate-400 border border-dashed border-slate-600 rounded-xl p-4">Sin conceptos. Busca una refacción o agrega mano de obra.</p>';
                pintarTotalesCotiz();
            };
            renderizarCotizador();
            window.pasarCarritoACotizador = () => {
                let agregadas = 0;
                if (!carrito.length) return mostrarToast('El carrito está vacío', 'err');
                if (!confirm('¿Pasar el carrito al cotizador y vaciarlo?')) return;
                const nombre = document.getElementById('carrito-cliente-nombre')?.value.trim();
                carrito.forEach(({ id, qty }) => {
                    const p = PRODUCTOS_MAP[id];
                    if (!p) return;
                    const descripcion = `#${p.id} ${p.nombre_refaccion} (${p.marca} ${p.modelo})`;
                    const previa = ITEMS_COTIZ.find((it) => it.descripcion === descripcion);
                    if (previa) previa.cantidad += qty;
                    else ITEMS_COTIZ.push({ descripcion, cantidad: qty, precio_unitario: precioCliente(p) });
                    agregadas += 1;
                });
                if (!agregadas) return mostrarToast('Las piezas del carrito ya no están disponibles', 'err');
                if (nombre) document.getElementById('cotiz-cliente').value = nombre;
                vaciarCarrito();
                cambiarVista('suite');
                activarSubtabSuite('cotizador');
                renderizarCotizador();
                mostrarToast('Refacciones enviadas al cotizador');
            };
            window.nuevaCotizacion = () => {
                if (ITEMS_COTIZ.length && !confirm('¿Borrar la cotización actual?')) return;
                ITEMS_COTIZ.splice(0);
                ['cotiz-orden-vinculada-id', 'cotiz-cliente', 'cotiz-telefono', 'cotiz-vehiculo', 'cotiz-placas', 'cotiz-notas', 'cotiz-buscador-prod', 'cotiz-extra-desc', 'cotiz-extra-monto']
                    .forEach((id) => { const el = document.getElementById(id); if (el) el.value = ''; });
                document.getElementById('cotiz-descuento').value = 0;
                document.getElementById('cotiz-iva').checked = false;
                document.getElementById('badge-orden-vinculada')?.classList.add('hidden');
                document.getElementById('cotiz-resultados-prod').innerHTML = '';
                const selector = document.getElementById('cotiz-select-orden');
                if (selector) selector.value = '';
                renderizarCotizador();
            };
            window.cargarOrdenEnCotizador = (id, cli, tel, veh, placas) => {
                activarSubtabSuite('cotizador');
                const anterior = document.getElementById('cotiz-orden-vinculada-id').value;
                let guardada = null;
                try { guardada = JSON.parse(document.querySelector(`[data-cot-orden="${id}"]`)?.dataset.cotizacion || 'null'); } catch { guardada = null; }
                if (guardada || anterior !== String(id)) {
                    const items = Array.isArray(guardada) ? guardada : (guardada?.items || []);
                    ITEMS_COTIZ.splice(0, ITEMS_COTIZ.length, ...items.map(i => ({ descripcion: String(i.descripcion || ''), cantidad: Number(i.cantidad) || 1, precio_unitario: Number(i.precio_unitario) || 0 })));
                    document.getElementById('cotiz-descuento').value = guardada?.descuento || 0;
                    document.getElementById('cotiz-iva').checked = !!guardada?.iva;
                    document.getElementById('cotiz-notas').value = guardada?.notas || '';
                    renderizarCotizador();
                }
                document.getElementById('btn-vincular-cotiz')?.classList.add('bg-amber-500', '!text-slate-950');
                document.getElementById('cotiz-orden-vinculada-id').value = id;
                const selector = document.getElementById('cotiz-select-orden');
                if (selector) selector.value = String(id);
                const b = document.getElementById('badge-orden-vinculada');
                b.textContent = `Orden #${id}`; b.classList.remove('hidden');
                document.getElementById('cotiz-cliente').value = cli || '';
                document.getElementById('cotiz-telefono').value = tel || '';
                document.getElementById('cotiz-vehiculo').value = veh || '';
                document.getElementById('cotiz-placas').value = placas || '';
            };

            window.descargarPdfCotizacion = async () => {
                if (!ITEMS_COTIZ.length) return mostrarToast('Agrega al menos una partida', 'err');
                const boton = document.getElementById('btn-pdf-cotiz');
                if (boton.disabled) return;
                const etiqueta = boton.innerHTML;
                boton.disabled = true;
                boton.innerHTML = '<span class="w-4 h-4 border-2 border-current border-t-transparent rounded-full animate-spin"></span> Generando…';
                try {
                const r = await fetch('/cotizacion/pdf', {
                    method: 'POST', headers: { 'X-CSRF-Token': CSRF_TOKEN, 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        cliente: document.getElementById('cotiz-cliente').value,
                        telefono: document.getElementById('cotiz-telefono').value,
                        vehiculo: document.getElementById('cotiz-vehiculo').value,
                        placas: document.getElementById('cotiz-placas').value,
                        descuento: +document.getElementById('cotiz-descuento').value || 0,
                        iva: document.getElementById('cotiz-iva').checked,
                        notas: document.getElementById('cotiz-notas').value,
                        items: ITEMS_COTIZ
                    })
                });
                if (!r.ok) {
                    const error = await r.json().catch(() => ({}));
                    return mostrarToast(typeof error.detail === 'string' ? error.detail : 'Error al generar PDF', 'err');
                }
                const a = document.createElement('a'); a.href = URL.createObjectURL(await r.blob()); a.download = /filename="?([^";]+)"?/.exec(r.headers.get('Content-Disposition') || '')?.[1] || 'Cotizacion_Taller.pdf'; a.click();
                } catch {
                    mostrarToast('Sin conexión al generar el PDF', 'err');
                } finally {
                    boton.disabled = false;
                    boton.innerHTML = etiqueta;
                }
            };

            window.vincularCotizacionAOrden = async () => {
                const id = document.getElementById('cotiz-orden-vinculada-id').value;
                if (!id) return mostrarToast('Abre el cotizador desde una orden en "Órdenes y QR"', 'err');
                if (!ITEMS_COTIZ.length) return mostrarToast('Agrega al menos un concepto', 'err');
                if (document.getElementById('btn-tarifa-cotiz')?.dataset.tarifa === 'taller' &&
                    !confirm('Tienes activa la Tarifa Taller. El cliente verá estos precios en su QR. ¿Publicarlos?')) return;
                const r = await fetch(`/suite/recepcion/${id}/vincular-cotizacion`, {
                    method: 'POST', headers: { 'X-CSRF-Token': CSRF_TOKEN, 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        items: ITEMS_COTIZ,
                        descuento: Math.max(0, +document.getElementById('cotiz-descuento').value || 0),
                        iva: document.getElementById('cotiz-iva').checked,
                        notas: document.getElementById('cotiz-notas').value.trim()
                    })
                });
                if (r.ok) {
                    const tarjeta = document.querySelector(`[data-cot-orden="${id}"]`);
                    if (tarjeta) tarjeta.dataset.cotizacion = JSON.stringify({ items: ITEMS_COTIZ, descuento: +document.getElementById('cotiz-descuento').value || 0, iva: document.getElementById('cotiz-iva').checked, notas: document.getElementById('cotiz-notas').value.trim() });
                    mostrarToast('Presupuesto vinculado al QR del cliente');
                }
            };

            const pintarFotos = (hid, lbl, prev, max) => {
                const fotos = hid.value ? JSON.parse(hid.value) : [];
                if (lbl) lbl.textContent = `${fotos.length} / ${max} fotos`;
                if (!prev) return;
                prev.innerHTML = fotos.map((s, i) => `<span class="relative inline-block"><img src="${s}" alt="Foto ${i + 1}" class="w-16 h-16 rounded-lg object-cover border"><button type="button" data-foto="${i}" aria-label="Quitar foto ${i + 1}" class="absolute -top-2 -right-2 w-6 h-6 rounded-full bg-red-600 text-white font-black leading-none">×</button></span>`).join('');
                prev.onclick = (e) => {
                    const boton = e.target.closest('[data-foto]');
                    if (!boton) return;
                    fotos.splice(Number(boton.dataset.foto), 1);
                    hid.value = JSON.stringify(fotos);
                    pintarFotos(hid, lbl, prev, max);
                };
            };
            const enlazarCamaraAcumulativa = (camId, hidId, lblId, prevId, max) => {
                const cam = document.getElementById(camId), hid = document.getElementById(hidId), lbl = document.getElementById(lblId);
                cam?.addEventListener('change', async () => {
                    const actual = hid.value ? JSON.parse(hid.value) : [];
                    for (const f of Array.from(cam.files || [])) {
                        if (actual.length >= max) break;
                        const b64 = await comprimirImagenDataURL(f);
                        if (b64) actual.push(b64);
                    }
                    hid.value = JSON.stringify(actual);
                    if (lbl) lbl.textContent = `${actual.length} / ${max} fotos listas`;
                    pintarFotos(hid, lbl, document.getElementById(prevId), max);
                    cam.value = '';
                });
            };
            enlazarCamaraAcumulativa('alta-cam-directa', 'url_imagen_string', 'contador-fotos-pieza', null, 6);
            enlazarCamaraAcumulativa('rec-foto-camara', 'rec-fotos-hidden', 'rec-contador-fotos', 'preview-fotos-rec', 6);
            enlazarCamaraAcumulativa('rec-foto-galeria', 'rec-fotos-hidden', 'rec-contador-fotos', 'preview-fotos-rec', 6);

            const cModal = document.getElementById('canvas-firma-modal');
            const trazos = [];
            if (cModal) {
                const ctxM = cModal.getContext('2d');
                let drawM = false;
                const posM = e => { const r = cModal.getBoundingClientRect(); return { x: (e.clientX - r.left) * (cModal.width / r.width), y: (e.clientY - r.top) * (cModal.height / r.height) }; };
                cModal.addEventListener('pointerdown', e => { if (ajustarCanvas(cModal, 3.2)) trazos.length = 0; trazos.push(ctxM.getImageData(0, 0, cModal.width, cModal.height)); if (trazos.length > 20) trazos.shift(); drawM = true; const p = posM(e); ctxM.beginPath(); ctxM.moveTo(p.x, p.y); });
                cModal.addEventListener('pointermove', e => { if (!drawM) return; const p = posM(e); ctxM.lineTo(p.x, p.y); ctxM.stroke(); });
                window.addEventListener('pointerup', () => drawM = false);
            }
            window.abrirModalFirmaAmpliada = () => document.getElementById('modal-firma-ampliada')?.classList.remove('hidden');
            window.cerrarModalFirmaAmpliada = () => document.getElementById('modal-firma-ampliada')?.classList.add('hidden');
            window.limpiarCanvasFirmaModal = () => { trazos.length = 0; cModal?.getContext('2d').clearRect(0, 0, cModal.width, cModal.height); };
            window.deshacerTrazoFirma = () => { const previo = trazos.pop(); if (previo) cModal.getContext('2d').putImageData(previo, 0, 0); };
            window.confirmarFirmaAmpliada = () => {
                const dest = document.getElementById('canvas-firma-recepcion');
                if (dest && cModal && trazos.length) {
                    ajustarCanvas(dest, 3.2);
                    const ctxD = dest.getContext('2d');
                    trazosRecepcion.push({ imagen: ctxD.getImageData(0, 0, dest.width, dest.height), firmada: firmaModificada });
                    ctxD.clearRect(0, 0, dest.width, dest.height);
                    const escala = Math.min(dest.width / cModal.width, dest.height / cModal.height);
                    const ancho = cModal.width * escala, alto = cModal.height * escala;
                    ctxD.drawImage(cModal, (dest.width - ancho) / 2, (dest.height - alto) / 2, ancho, alto);
                    marcarFirma(true);
                }
                cerrarModalFirmaAmpliada();
            };
            let PUNTOS_CARROCERIA = [];
            window.marcarGolpeAuto = (e) => {
                const pin = e.target.closest('[data-pin]');
                if (pin) { PUNTOS_CARROCERIA.splice(Number(pin.dataset.pin), 1); renderizarPinesDiagrama(); return; }
                const cont = document.getElementById('contenedor-diagrama-auto');
                if (!cont) return;
                const chk = document.getElementById('chk-sin-golpes');
                if (chk) chk.checked = false;
                const r = cont.getBoundingClientRect();
                const xPct = Math.round(((e.clientX - r.left) / r.width) * 100);
                const yPct = Math.round(((e.clientY - r.top) / r.height) * 100);
                const lado = yPct < 50 ? 'Lado Copiloto' : 'Lado Piloto';
                const parte = xPct < 30 ? ['Salpicadera delantera', 'Cofre / fascia delantera'] : xPct > 72 ? ['Salpicadera trasera', 'Cajuela / fascia trasera'] : ['Puertas', 'Toldo / cristales'];
                const zona = (yPct > 30 && yPct < 70) ? parte[1] : `${parte[0]} (${lado})`;
                const tipo = document.querySelector('.btn-dano[aria-checked="true"]')?.dataset || { tipo: 'Golpe', inicial: 'G', color: '#dc2626' };
                PUNTOS_CARROCERIA.push({ xPct, yPct, zona, tipo: tipo.tipo, inicial: tipo.inicial, color: tipo.color });
                renderizarPinesDiagrama();
            };
            document.getElementById('tipos-dano')?.addEventListener('click', (e) => {
                const boton = e.target.closest('.btn-dano');
                if (!boton) return;
                document.querySelectorAll('.btn-dano').forEach((b) => b.setAttribute('aria-checked', String(b === boton)));
            });
            window.limpiarMarcadoresAuto = () => { PUNTOS_CARROCERIA = []; renderizarPinesDiagrama(); };
            function renderizarPinesDiagrama() {
                const capa = document.getElementById('capa-pines-auto');
                if (capa) capa.innerHTML = PUNTOS_CARROCERIA.map((p, i) =>
                    `<span data-pin="${i}" title="${p.tipo}: tocar para quitar" style="left:${p.xPct}%;top:${p.yPct}%;background:${p.color}" class="pointer-events-auto cursor-pointer absolute -translate-x-1/2 -translate-y-1/2 w-7 h-7 rounded-full border-2 border-white shadow text-white text-[11px] font-black flex items-center justify-center">${p.inicial}</span>`
                ).join('');
                const lista = document.getElementById('lista-danos');
                if (lista) lista.innerHTML = PUNTOS_CARROCERIA.map((p, i) => `<li class="flex items-center gap-1.5 border border-slate-300 rounded-full pl-3 pr-1 py-1 text-xs font-bold">#${i + 1} [${escaparHTML(p.tipo)}] ${escaparHTML(p.zona)}<button type="button" data-quitar="${i}" aria-label="Quitar daño ${i + 1}" class="w-6 h-6 rounded-full bg-red-600 text-white leading-none">×</button></li>`).join('');
                const hid = document.getElementById('rec-danos-hidden');
                if (hid) hid.value = PUNTOS_CARROCERIA.length ? PUNTOS_CARROCERIA.map((p, i) => `#${i + 1} [${p.tipo}] ${p.zona}`).join(' | ') : 'Carrocería sin golpes visibles';
            }            
            const formRecepcion = document.getElementById('form-recepcion-taller');
            formRecepcion?.addEventListener('submit', (e) => {
                const boton = document.getElementById('btn-guardar-recepcion');
                if (boton.disabled) return e.preventDefault();
                prepararEnvioRecepcion();
                boton.disabled = true;
                boton.innerHTML = '<span class="w-4 h-4 border-2 border-white border-t-transparent rounded-full animate-spin"></span> Guardando…';
            });
            document.getElementById('lista-danos')?.addEventListener('click', (e) => {
                const boton = e.target.closest('[data-quitar]');
                if (!boton) return;
                PUNTOS_CARROCERIA.splice(Number(boton.dataset.quitar), 1);
                renderizarPinesDiagrama();
            });
            const proximo = formRecepcion?.querySelector('[name="proximo_servicio_fecha"]');
            if (proximo) proximo.min = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/Cancun' }).format(new Date());
            window.prepararEnvioRecepcion = () => {
                const accs = Array.from(document.querySelectorAll('.chk-acc-rec:checked')).map(c => c.value).join(' • ');
                document.getElementById('rec-inventario-hidden').value = accs;
                const c = document.getElementById('canvas-firma-recepcion');
                if (c && firmaModificada) document.getElementById('rec-firma-hidden').value = c.toDataURL('image/png');
            };
            activarSubtabSuite(tabUrl === 'suite' && subUrl ? subUrl : 'recepcion');
            window.buscarProductoParaCotiz = (q) => {
                const cont = document.getElementById('cotiz-resultados-prod');
                if (!cont) return;
                const txt = (q || '').trim().toLowerCase();
                if (!txt) { cont.innerHTML = ''; return; }
                const res = PRODUCTOS_LISTA.filter(p => `#${p.id} ${p.sku||''} ${p.nombre_refaccion} ${p.marca} ${p.modelo}`.toLowerCase().includes(txt)).slice(0, 5);
                cont.innerHTML = res.map(p => {
                    const taller = document.getElementById('btn-tarifa-cotiz')?.dataset.tarifa === 'taller';
                    const pr = taller ? Number(p.precio_sugerido) : precioCliente(p);
                    return `<div class="flex justify-between items-center bg-white p-2 rounded-lg border text-xs"><span class="font-bold truncate pr-2">#${p.id} ${escaparHTML(p.nombre_refaccion)} (${escaparHTML(p.marca)})</span><button type="button" data-cotiz-id="${p.id}" data-cotiz-precio="${pr}" class="bg-blue-600 text-white font-black px-2.5 py-1 rounded-lg shrink-0">+ $${pr}</button></div>`;
                }).join('') || '<p class="text-[11px] text-slate-400">Sin resultados</p>';
            };

            document.getElementById('cotiz-resultados-prod')?.addEventListener('click', (e) => {
                const boton = e.target.closest('[data-cotiz-id]');
                const pieza = boton && PRODUCTOS_MAP[boton.dataset.cotizId];
                if (!pieza) return;
                ITEMS_COTIZ.push({ descripcion: `#${pieza.id} ${pieza.nombre_refaccion}`, cantidad: 1, precio_unitario: Number(boton.dataset.cotizPrecio) });
                renderizarCotizador();
                mostrarToast('Agregado');
            });
            const botonTarifa = document.getElementById('btn-tarifa-cotiz');
            botonTarifa?.addEventListener('click', () => {
                const taller = botonTarifa.dataset.tarifa !== 'taller';
                botonTarifa.dataset.tarifa = taller ? 'taller' : 'publico';
                botonTarifa.querySelector('span').textContent = taller ? 'Tarifa Taller' : 'Tarifa Público';
                buscarProductoParaCotiz(document.getElementById('cotiz-buscador-prod').value);
            });
            const selectorOrden = document.getElementById('cotiz-select-orden');
            selectorOrden?.addEventListener('change', () => {
                const o = selectorOrden.selectedOptions[0];
                if (o.value) return cargarOrdenEnCotizador(o.value, o.dataset.cliente, o.dataset.telefono, o.dataset.vehiculo, o.dataset.placas);
                document.getElementById('cotiz-orden-vinculada-id').value = '';
                document.getElementById('badge-orden-vinculada').classList.add('hidden');
                document.getElementById('btn-vincular-cotiz')?.classList.remove('bg-amber-500', '!text-slate-950');
            });

            window.enviarCotizacionWhatsApp = () => {
                if (!ITEMS_COTIZ.length) return mostrarToast('Agrega al menos una partida', 'err');
                const cli = document.getElementById('cotiz-cliente')?.value || 'Cliente';
                const veh = document.getElementById('cotiz-vehiculo')?.value || '';
                const tel = (document.getElementById('cotiz-telefono')?.value || '').replace(/\D/g, '');
                let lineas = [`*COTIZACIÓN — ${NOMBRE_TALLER.toUpperCase()}*`, `Cliente: ${cli}`];
                if (veh) lineas.push(`Vehículo: ${veh}`);
                lineas.push('');
                ITEMS_COTIZ.forEach(it => lineas.push(`• (${it.cantidad}x) ${it.descripcion} — $${(it.cantidad * it.precio_unitario).toLocaleString('es-MX', { minimumFractionDigits: 2 })}`));
                const texto = (id) => document.getElementById(id)?.textContent || '$0.00';
                const conDescuento = (+document.getElementById('cotiz-descuento').value || 0) > 0;
                const conIva = document.getElementById('cotiz-iva').checked;
                lineas.push('');
                lineas.push(`Subtotal: ${texto('cotiz-subtotal')}`);
                if (conDescuento) lineas.push(`Descuento: -${texto('cotiz-desc-display')}`);
                if (conIva) lineas.push(`IVA (16%): ${texto('cotiz-iva-display')}`);
                lineas.push(`*TOTAL NETO: ${texto('cotiz-total-display')}*`);
                const notas = document.getElementById('cotiz-notas').value.trim();
                if (notas) lineas.push(`Notas: ${notas}`);
                const txt = encodeURIComponent(lineas.join('\n'));
                const url = tel ? `https://wa.me/52${tel.slice(-10)}?text=${txt}` : `https://wa.me/?text=${txt}`;
                window.open(url, '_blank');
            };

            window.filtrarDiagramasTabla = (q) => {
                window.Boveda.filtrar(q);
                const palabras = (q || '').trim().toLowerCase().split(/\s+/).filter(Boolean);
                document.querySelectorAll('.item-diagrama').forEach(el => {
                    el.classList.toggle('hidden', !palabras.every(p => (el.dataset.busqueda || '').toLowerCase().includes(p)));
                });
            };

            window.limpiarBorradorChecklist = () => {
                document.getElementById('form-recepcion-taller')?.reset();
                limpiarMarcadoresAuto();
                limpiarFirmaRecepcion();
                document.getElementById('rec-fotos-hidden').value = '';
                document.getElementById('preview-fotos-rec').innerHTML = '';
                document.getElementById('rec-contador-fotos').textContent = '0 / 6 fotos';
                mostrarToast('Formulario reiniciado');
            };

            document.body.style.opacity = '1';
        });
    
        // Salud del servidor (solo Administrador)
        async function revisarSaludServidor() {
            try {
                const r = await fetch('/health/metrics');
                if (!r.ok) return;
                const s = await r.json();
                document.getElementById('banner-alerta-ram')?.classList.toggle('hidden', !s.alerta_75);
                const barra = document.getElementById('bi-ram-barra');
                if (!barra) return;
                barra.style.width = `${Math.min(s.porcentaje_uso, 100)}%`;
                barra.style.backgroundColor = s.alerta_75 ? '#dc2626' : '#16a34a';
                document.getElementById('bi-ram-texto').textContent = `RAM ${s.ram_usada_mb} de ${s.ram_limite_mb} MB (${s.porcentaje_uso}%)`;
                document.getElementById('bi-db-texto').textContent = `Conexiones activas: ${s.conexiones_activas} (pool de ${s.pool_tamano})`;
            } catch { /* sin conexión: se reintenta en el siguiente ciclo */ }
        }
        if (ES_ADMIN) { revisarSaludServidor(); setInterval(revisarSaludServidor, 60000); }

// --- BÓVEDA DE DIAGRAMAS (Google Drive) ---
window.Boveda = (() => {
    const $ = (id) => document.getElementById(id);
    const limpio = (s) => s.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
    const nodo = (tag, clase, texto) => Object.assign(document.createElement(tag), { className: clase || '', textContent: texto || '' });
    let marcas = null, marcaActual = null, consulta = '', abierto = false, completo = false;
    let pdf = null, tarea = null, dibujo = null, pag = 1, escala = 1, invertido = false, turno = 0;

    async function cargar(forzar = false) {
        if (!$('boveda') || (marcas && !forzar)) return;
        $('boveda-estado').textContent = 'Sincronizando con Google Drive…';
        try {
            const r = await fetch(`/suite/diagramas/drive-catalogo${forzar ? '?forzar=1' : ''}`);
            const d = await r.json().catch(() => ({}));
            if (!r.ok) throw new Error(d.detail || 'No se pudo cargar la bóveda');
            marcas = d.marcas;
            marcaActual = marcas.find((m) => m.marca === marcaActual?.marca) || null;
            $('boveda-estado').textContent = marcas.length ? '' : 'La bóveda todavía no tiene carpetas de marcas.';
            pintar();
        } catch (e) {
            $('boveda-estado').textContent = e.message;
        }
    }

    function tarjetaMarca(m) {
        const b = nodo('button', 'flex flex-col items-center gap-1 p-3 rounded-xl bg-slate-950 border border-slate-700 text-white');
        b.type = 'button';
        const img = nodo('img', 'h-12 w-12 object-contain brightness-0 invert');
        img.alt = '';
        img.onerror = () => { img.onerror = null; img.classList.remove('brightness-0', 'invert'); img.src = '/static/logo.png'; };
        img.src = `https://raw.githubusercontent.com/filippofilip95/car-logos-dataset/master/logos/optimized/${limpio(m.marca).trim().replace(/\s+/g, '-')}.png`;
        b.append(img, nodo('strong', 'text-xs', m.marca), nodo('span', 'text-[10px] text-slate-400', `${m.archivos.length} archivos`));
        b.onclick = () => { marcaActual = m; pintar(); };
        return b;
    }

    function pintar() {
        if (!marcas) return;
        const palabras = limpio(consulta).split(/\s+/).filter(Boolean);
        const lista = palabras.length || marcaActual;
        $('boveda-marcas').classList.toggle('hidden', abierto || !!lista);
        $('boveda-archivos').classList.toggle('hidden', abierto || !lista);
        if (!lista) return $('boveda-marcas').replaceChildren(...marcas.map(tarjetaMarca));
        const grupos = new Map();
        for (const m of (palabras.length ? marcas : [marcaActual])) {
            for (const a of m.archivos) {
                const texto = limpio(`${m.marca} ${a.modelo} ${a.nombre}`);
                if (!palabras.every((p) => texto.includes(p))) continue;
                const titulo = palabras.length ? `${m.marca} / ${a.modelo}` : a.modelo;
                if (!grupos.has(titulo)) grupos.set(titulo, []);
                grupos.get(titulo).push(a);
            }
        }
        const partes = [];
        if (!palabras.length) {
            const volver = nodo('button', 'px-3 py-2 rounded-lg bg-slate-800 border border-slate-700 text-white font-black text-xs', '⬅ Volver a Marcas');
            volver.type = 'button';
            volver.onclick = () => { marcaActual = null; pintar(); };
            partes.push(volver, nodo('h4', 'font-black text-base', marcaActual.marca));
        }
        for (const [titulo, archivos] of grupos) {
            partes.push(nodo('h5', 'text-xs font-black text-amber-400', `📁 ${titulo}`));
            for (const a of archivos) {
                const b = nodo('button', 'w-full flex justify-between gap-2 text-left p-3 rounded-xl bg-slate-950 border border-slate-700 text-white text-xs font-bold');
                b.type = 'button';
                b.append(nodo('span', 'min-w-0 break-words', a.nombre), nodo('span', 'shrink-0 text-slate-400', `${a.tipo === 'pdf' ? 'PDF' : 'Imagen'} · ${a.mb} MB`));
                b.onclick = () => abrir(a);
                partes.push(b);
            }
        }
        if (!grupos.size) partes.push(nodo('p', 'text-xs text-slate-400', 'Sin coincidencias en la bóveda.'));
        $('boveda-archivos').replaceChildren(...partes);
    }

    function progreso(cargado, total, archivo) {
        const pct = total ? Math.min(100, Math.round(cargado * 100 / total)) : 0;
        $('boveda-barra').style.width = `${pct}%`;
        $('boveda-porcentaje').textContent = `${pct}% · ${(cargado / 1048576).toFixed(1)} MB de ${(total ? total / 1048576 : archivo.mb).toFixed(1)} MB`;
    }

    async function abrir(a) {
        cerrar();
        const mio = ++turno, url = `/suite/diagramas/drive-archivo/${a.id}`, esPdf = a.tipo === 'pdf';
        abierto = true; pag = 1; escala = 1;
        pintar();
        $('boveda-visor').classList.replace('hidden', 'flex');
        $('boveda-canvas').classList.toggle('hidden', !esPdf);
        $('boveda-img').classList.toggle('hidden', esPdf);
        document.querySelectorAll('#boveda [data-pdf]').forEach((e) => e.classList.toggle('hidden', !esPdf));
        $('boveda-progreso').classList.remove('hidden');
        progreso(0, 0, a);
        const fallo = () => { $('boveda-porcentaje').textContent = 'No se pudo abrir el archivo. Cierra e intenta de nuevo.'; };
        if (!esPdf) {
            const img = $('boveda-img');
            img.onload = () => { $('boveda-progreso').classList.add('hidden'); zoom(0); };
            img.onerror = fallo;
            img.src = url;
            return;
        }
        if (!window.pdfjsLib) return fallo();
        pdfjsLib.GlobalWorkerOptions.workerSrc = 'https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js';
        tarea = pdfjsLib.getDocument({ url });
        tarea.onProgress = (p) => progreso(p.loaded, p.total, a);
        try {
            const doc = await tarea.promise;
            if (mio !== turno) return;
            pdf = doc;
            $('boveda-progreso').classList.add('hidden');
            await dibujar();
        } catch {
            if (mio === turno) fallo();
        }
    }

    async function dibujar() {
        if (!pdf) return;
        const mio = turno, hoja = await pdf.getPage(pag);
        if (mio !== turno) return;
        dibujo?.cancel();
        const base = hoja.getViewport({ scale: 1 });
        const vista = hoja.getViewport({ scale: ($('boveda-lienzo').clientWidth / base.width) * escala });
        const canvas = $('boveda-canvas');
        const densidad = Math.min(window.devicePixelRatio || 1, 2);
        canvas.width = vista.width * densidad; canvas.height = vista.height * densidad;
        canvas.style.width = `${vista.width}px`; canvas.style.height = `${vista.height}px`;
        dibujo = hoja.render({ canvasContext: canvas.getContext('2d'), viewport: vista, transform: [densidad, 0, 0, densidad, 0, 0] });
        dibujo.promise.catch(() => {});
        document.querySelectorAll('#boveda [data-pag]').forEach((e) => { e.textContent = `Página ${pag} / ${pdf.numPages}`; });
    }

    function pagina(paso) {
        if (!pdf) return;
        pag = Math.min(pdf.numPages, Math.max(1, pag + paso));
        dibujar();
    }

    function zoom(paso) {
        escala = Math.min(4, Math.max(0.5, escala + paso * 0.25));
        $('boveda-img').style.width = `${$('boveda-lienzo').clientWidth * escala}px`;
        dibujar();
    }

    function invertir() {
        invertido = !invertido;
        for (const id of ['boveda-canvas', 'boveda-img']) $(id).style.filter = invertido ? 'invert(0.9) hue-rotate(180deg)' : '';
    }

    function expandir(valor = !completo) {
        completo = valor;
        const visor = $('boveda-visor');
        for (const c of ['fixed', 'inset-0', 'z-[55]', 'h-screen', 'rounded-none']) visor.classList.toggle(c, completo);
        visor.style.margin = completo ? '0' : '';
        $('boveda-lienzo').classList.toggle('max-h-[75vh]', !completo);
        $('boveda-pildora').classList.toggle('hidden', !completo);
        $('boveda-pildora').classList.toggle('flex', completo);
        $('boveda-expandir').textContent = completo ? 'Normal' : 'Expandir';
        zoom(0);
    }

    function cerrar() {
        if (!abierto) return;
        if (completo) expandir(false);
        turno += 1; abierto = false;
        dibujo?.cancel(); tarea?.destroy();
        pdf = null; tarea = null; dibujo = null;
        const canvas = $('boveda-canvas');
        canvas.width = 0; canvas.height = 0;
        const img = $('boveda-img');
        img.onload = null; img.onerror = null; img.removeAttribute('src');
        $('boveda-visor').classList.replace('flex', 'hidden');
        pintar();
    }

    function atras() {
        if (!abierto || !$('boveda').offsetParent) return false;
        if (completo) expandir(false); else cerrar();
        return true;
    }

    return { cargar, filtrar: (q) => { consulta = q || ''; if (abierto) cerrar(); else pintar(); }, cerrar, pagina, zoom, invertir, expandir, atras };
})();
