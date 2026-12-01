/* Champ « Code de suivi » : majuscules, 8 caractères, tiret ajouté automatiquement
 * (N3B2-7A4W), y compris lors d'un collage. Sans ce script, le format reste contrôlé
 * par l'attribut pattern et le serveur normalise le code. */
(function () {
    'use strict';
    var input = document.getElementById('code');
    if (!input) {
        return;
    }

    function clean(raw) {
        return (raw || '').toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 8);
    }

    function format(raw) {
        var code = clean(raw);
        return code.length > 4 ? code.slice(0, 4) + '-' + code.slice(4) : code;
    }

    function apply() {
        // Conserve la position du curseur en comptant les caractères utiles qui le précèdent.
        var caret = input.selectionStart === null ? input.value.length : input.selectionStart;
        var before = clean(input.value.slice(0, caret)).length;
        var value = format(input.value);
        if (value !== input.value) {
            input.value = value;
            var pos = before > 4 ? before + 1 : before;
            input.setSelectionRange(pos, pos);
        }
    }

    input.addEventListener('input', apply);
    input.addEventListener('paste', function (event) {
        var data = event.clipboardData || window.clipboardData;
        if (!data) {
            return;
        }
        event.preventDefault();
        // Texte collé depuis un SMS ou un email (« Code de suivi : N3B2-7A4W ») : on en
        // extrait le code ; à défaut, on garde ses lettres et chiffres.
        var text = (data.getData('text') || '').toUpperCase();
        var found = text.match(/(^|[^A-Z0-9])([A-Z0-9]{4}-?[A-Z0-9]{4})(?![A-Z0-9])/);
        input.value = format(found ? found[2] : text);
        input.setSelectionRange(input.value.length, input.value.length);
    });
    apply();
})();
