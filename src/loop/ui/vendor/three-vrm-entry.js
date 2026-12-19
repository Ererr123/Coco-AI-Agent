// What her avatar uses from three.js (MIT) and @pixiv/three-vrm (MIT), bundled into three-vrm-bundle.js so the
// window works offline and loads one file. Their licence texts are kept at the end of the bundle. To rebuild:
//   npm install three@0.187.0 @pixiv/three-vrm@3.6.1 esbuild@0.25
//   npx esbuild three-vrm-entry.js --bundle --format=esm --minify --legal-comments=eof --outfile=three-vrm-bundle.js
export { Scene, PerspectiveCamera, WebGLRenderer, DirectionalLight, AmbientLight, Vector2, Vector3, Quaternion, Euler,
         MathUtils, SRGBColorSpace, Object3D, Group, Mesh, InstancedMesh, Box3, MeshStandardMaterial, MeshBasicMaterial,
         DoubleSide, Color, Shape, ExtrudeGeometry, Matrix4, TorusGeometry, CircleGeometry, CylinderGeometry,
         SphereGeometry, TubeGeometry, CatmullRomCurve3,
         AnimationMixer, AnimationClip, QuaternionKeyframeTrack, VectorKeyframeTrack, LoopOnce, LoopRepeat } from "three";
         // From Group on: her look, accessories and props (look.js, accessories.js); from AnimationMixer on: her
         // body clips (anims.js)
export { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
export { FBXLoader } from "three/examples/jsm/loaders/FBXLoader.js";   // Mixamo clips (anims.js)
export { VRMLoaderPlugin, VRMUtils, VRMExpression, VRMExpressionMorphTargetBind, VRMExpressionPresetName,
         VRMHumanBoneName, VRMSpringBoneCollider, VRMSpringBoneColliderShapeCapsule,
         VRMSpringBoneColliderShapeSphere } from "@pixiv/three-vrm";
         // VRMExpression on: her smirk (look.js); VRMSpringBoneCollider on: her body for her hair and coat (body.js)
