#version 100
precision mediump float;
varying vec2 v_texcoord;
uniform sampler2D tex;

void main() {
    vec2 uv = v_texcoord;
    uv.x = (uv.x > 0.5) ? (1.0 - uv.x) : uv.x;
    uv.y = (uv.y > 0.5) ? (1.0 - uv.y) : uv.y;
    gl_FragColor = texture2D(tex, uv);
}
