// What her avatar uses from three.js (MIT) and @pixiv/three-vrm (MIT), bundled into three-vrm-bundle.js so the
// window works offline and loads one file. Their licence texts are kept at the end of the bundle. To rebuild:
//   npm install three@0.187.0 @pixiv/three-vrm@3.6.1 esbuild@0.25
//   npx esbuild three-vrm-entry.js --bundle --format=esm --minify --legal-comments=eof --outfile=three-vrm-bundle.js
export { Scene, PerspectiveCamera, WebGLRenderer, DirectionalLight, AmbientLight, Vector3, Quaternion,
         MathUtils, SRGBColorSpace, Object3D, Group, Mesh, Box3, MeshStandardMaterial, MeshBasicMaterial,
         TorusGeometry, Color, Shape, ExtrudeGeometry, Matrix4 } from "three";
         // From Group on: her look, earring and tattoo (look.js, accessories.js)
export { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
export { VRMLoaderPlugin, VRMUtils, VRMExpression,
         VRMExpressionMorphTargetBind } from "@pixiv/three-vrm";   // The last two: her smirk (look.js)
