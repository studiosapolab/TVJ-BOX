#version 100
precision mediump float;
varying vec2 v_texcoord;
uniform sampler2D tex;
uniform float u_amt;

void main() {
    float shift = 0.01 * ((u_amt > 0.0) ? u_amt : 0.7);
    float r = texture2D(tex, vec2(clamp(v_texcoord.x + shift, 0.0, 1.0), v_texcoord.y)).r;
    float g = texture2D(tex, v_texcoord).g;
    float b = texture2D(tex, vec2(clamp(v_texcoord.x - shift, 0.0, 1.0), v_texcoord.y)).b;
    gl_FragColor = vec4(r, g, b, 1.0);
}
