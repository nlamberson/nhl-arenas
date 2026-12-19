# Frontend

The frontend uses Expo SDK 58, Expo Router, React Native, TypeScript, NativeWind, and Gluestack UI for native and web.

- Reuse components from `src/components/ui/`. For controls, use the existing Gluestack components or their local adapters instead of creating parallel button, input, or select implementations.
- React Native Web renders `Pressable` as a `<button>`. Never nest interactive controls: in particular, do not put a Gluestack `Button` inside an interactive `CardSurface`. Use one interactive element for an action and render any nested labels or icons as non-interactive content.
- Use `ButtonIcon` with icons from `lucide-react-native` following existing Gluestack usage.
- Use Expo Router for navigation and follow the existing patterns in the relevant screen and component.
- DO NOT use React Native components without confirmation that its allowed first.
- Use Gluestack v3 Components first, recommend upgrades down the line if needed.

Run `npm --prefix frontend run typecheck` after frontend changes. For web-specific changes, run `npm --prefix frontend run build:web` when practical.
