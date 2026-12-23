(function() {
	// \0rolldown/runtime.js
	var __create = Object.create;
	var __defProp = Object.defineProperty;
	var __getOwnPropDesc = Object.getOwnPropertyDescriptor;
	var __getOwnPropNames = Object.getOwnPropertyNames;
	var __getProtoOf = Object.getPrototypeOf;
	var __hasOwnProp = Object.prototype.hasOwnProperty;
	var __commonJSMin = (cb, mod) => () => (mod || (cb((mod = { exports: {} }).exports, mod, mod.exports), cb = null), mod.exports);
	var __copyProps = (to, from, except, desc) => {
		if (from && typeof from === "object" || typeof from === "function") for (var keys = __getOwnPropNames(from), i = 0, n = keys.length, key; i < n; i++) {
			key = keys[i];
			if (!__hasOwnProp.call(to, key) && key !== except) __defProp(to, key, {
				get: ((k) => from[k]).bind(null, key),
				enumerable: !(desc = __getOwnPropDesc(from, key)) || desc.enumerable
			});
		}
		return to;
	};
	var __toESM = (mod, isNodeMode, target) => (target = mod != null ? __create(__getProtoOf(mod)) : {}, __copyProps(isNodeMode || !mod || !mod.__esModule || !__hasOwnProp.call(mod, "default") ? __defProp(target, "default", {
		value: mod,
		enumerable: true
	}) : target, mod));
	// \0desk:react.cjs
	var require__desk_react = __commonJSMin(((exports, module) => {
		module.exports = DeskLibs.react;
	}));
	// \0desk:react-dom/client.cjs
	var require_client = __commonJSMin(((exports, module) => {
		module.exports = DeskLibs.reactDomClient;
	}));
	// src/index.css
	var import__desk_react = __toESM(require__desk_react(), 1);
	var import_client = require_client();
	// node_modules/lucide-react/dist/esm/shared/src/utils/toKebabCase.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var toKebabCase = (string) => string?.replace(/([a-z0-9])([A-Z])/g, "$1-$2").toLowerCase();
	// node_modules/lucide-react/dist/esm/shared/src/utils/toLucideIconData.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	function toLucideIconData(iconName, iconNode, aliases = []) {
		if (iconNode == null) throw new Error("[lucide]: iconNode is required when icon name is used");
		return {
			name: toKebabCase(iconName),
			size: 24,
			node: iconNode,
			...aliases.length > 0 ? { aliases } : {}
		};
	}
	// node_modules/lucide-react/dist/esm/shared/src/utils/toCamelCase.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var toCamelCase = (string) => {
		let out = "";
		let upperNext = false;
		for (const ch of string) {
			if (ch === "-" || ch === "_" || ch <= " ") {
				upperNext = out.length > 0;
				continue;
			}
			if (out.length === 0) out += ch.toLowerCase();
			else out += upperNext ? ch.toUpperCase() : ch;
			upperNext = false;
		}
		return out;
	};
	// node_modules/lucide-react/dist/esm/shared/src/utils/toPascalCase.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var toPascalCase = (string) => {
		const camelCase = toCamelCase(string);
		return camelCase.charAt(0).toUpperCase() + camelCase.slice(1);
	};
	// node_modules/lucide-react/dist/esm/shared/src/utils/mergeClasses.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var mergeClasses = (...classes) => classes.filter((className, index, array) => {
		return Boolean(className) && className.trim() !== "" && array.indexOf(className) === index;
	}).join(" ").trim();
	// node_modules/lucide-react/dist/esm/shared/src/build/defaultAttributes.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var defaultAttributes = {
		xmlns: "http://www.w3.org/2000/svg",
		width: 24,
		height: 24,
		viewBox: "0 0 24 24",
		fill: "none",
		stroke: "currentColor",
		"stroke-width": 2,
		"stroke-linecap": "round",
		"stroke-linejoin": "round"
	};
	// node_modules/lucide-react/dist/esm/shared/src/build/buildLucideIconNode.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	function isDefined(value) {
		return value !== null && value !== void 0;
	}
	function buildLucideIconNode(icon, params = {}) {
		const attributeNames = params.attributeNames ?? {};
		const getAttributeName = (attributeName) => attributeNames[attributeName] ?? attributeName;
		const viewBoxWidth = icon.size ?? icon.width ?? defaultAttributes["width"];
		const viewBoxHeight = icon.size ?? icon.height ?? defaultAttributes["height"];
		const aliasClassNames = icon.aliases?.filter((alias) => typeof alias === "string" && alias.trim() !== "").map((alias) => `lucide-${alias}`) ?? [];
		const iconClassNames = [...icon.name ? [`lucide-${icon.name}`] : [], ...aliasClassNames];
		const classNamesFromClassName = params.className?.split(" ").filter(Boolean) ?? [];
		const className = params.includeDefaultClasses === false ? mergeClasses(...classNamesFromClassName) : mergeClasses("lucide", ...iconClassNames, ...classNamesFromClassName);
		const calculatedStrokeWidth = params.absoluteStrokeWidth ? Number(params.strokeWidth ?? defaultAttributes["stroke-width"]) * Number(icon.size ?? icon.width ?? defaultAttributes["width"]) / Number(params.size ?? params.width ?? defaultAttributes["width"]) : params.strokeWidth ?? defaultAttributes["stroke-width"];
		return [
			"svg",
			{
				...Object.entries(defaultAttributes).reduce((attrs, [attrName, value]) => {
					attrs[getAttributeName(attrName)] = value;
					return attrs;
				}, {}),
				..."color" in params && params.color && { [getAttributeName("stroke")]: params.color },
				..."size" in params && isDefined(params.size) && {
					[getAttributeName("width")]: params.size,
					[getAttributeName("height")]: params.size
				},
				..."width" in params && isDefined(params.width) && { [getAttributeName("width")]: params.width },
				..."height" in params && isDefined(params.height) && { [getAttributeName("height")]: params.height },
				[getAttributeName("stroke-width")]: calculatedStrokeWidth,
				...className && { [getAttributeName("class")]: className },
				[getAttributeName("viewBox")]: `0 0 ${viewBoxWidth} ${viewBoxHeight}`,
				...params.hasA11yProp === false ? { [getAttributeName("aria-hidden")]: "true" } : {},
				..."attributes" in params && params.attributes
			},
			icon.node.map((child) => {
				const [name, attrs, children] = child;
				const nextAttrs = params.nonScalingStroke ? {
					[getAttributeName("vector-effect")]: "non-scaling-stroke",
					...attrs
				} : attrs;
				return children ? [
					name,
					nextAttrs,
					children
				] : [name, nextAttrs];
			})
		];
	}
	// node_modules/lucide-react/dist/esm/shared/src/build/buildLucideIconForReact.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	function buildLucideIconForReact(icon, params = {}) {
		return buildLucideIconNode(icon, {
			...params,
			attributeNames: {
				...params.attributeNames,
				class: "className",
				"stroke-width": "strokeWidth",
				"stroke-linecap": "strokeLinecap",
				"stroke-linejoin": "strokeLinejoin",
				"vector-effect": "vectorEffect"
			}
		});
	}
	// node_modules/lucide-react/dist/esm/shared/src/utils/hasA11yProp.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var hasA11yProp = (props) => {
		for (const prop in props) if (prop.startsWith("aria-") || prop === "role" || prop === "title") return true;
		return false;
	};
	// node_modules/lucide-react/dist/esm/context.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var LucideContext = (0, import__desk_react.createContext)({});
	var useLucideContext = () => (0, import__desk_react.useContext)(LucideContext);
	// node_modules/lucide-react/dist/esm/Icon.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var Icon = (0, import__desk_react.forwardRef)(({ color, size, width, height, strokeWidth, absoluteStrokeWidth, nonScalingStroke, className = "", children, iconNode = [], icon = {
		node: iconNode,
		aliases: [],
		size: 24
	}, ...rest }, ref) => {
		const { size: contextSize = 24, strokeWidth: contextStrokeWidth = 2, absoluteStrokeWidth: contextAbsoluteStrokeWidth = false, nonScalingStroke: contextNonScalingStroke = false, color: contextColor = "currentColor", className: contextClass = "" } = useLucideContext() ?? {};
		const hasAccessibleProp = Boolean(children) || hasA11yProp(rest);
		const [name, svgAttributes, builtIconNode = []] = buildLucideIconForReact(icon, {
			color: color ?? contextColor,
			width: width ?? size ?? contextSize,
			height: height ?? size ?? contextSize,
			strokeWidth: strokeWidth ?? contextStrokeWidth,
			absoluteStrokeWidth: absoluteStrokeWidth ?? contextAbsoluteStrokeWidth,
			nonScalingStroke: nonScalingStroke ?? contextNonScalingStroke,
			className: mergeClasses(contextClass, className),
			hasA11yProp: hasAccessibleProp,
			attributes: rest
		});
		return (0, import__desk_react.createElement)(name, {
			ref,
			...svgAttributes
		}, [...builtIconNode.map(([tag, attrs]) => (0, import__desk_react.createElement)(tag, attrs)), ...Array.isArray(children) ? children : [children]]);
	});
	// node_modules/lucide-react/dist/esm/createLucideIcon.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	function createLucideIcon(iconDataOrName, iconNode = [], aliases = []) {
		const iconData = typeof iconDataOrName === "string" ? toLucideIconData(iconDataOrName, iconNode, aliases) : iconDataOrName;
		const Component = (0, import__desk_react.forwardRef)(({ className, ...props }, ref) => (0, import__desk_react.createElement)(Icon, {
			ref,
			icon: iconData,
			className,
			...props
		}));
		if (iconData.name) Component.displayName = toPascalCase(iconData.name);
		return Component;
	}
	// node_modules/lucide-react/dist/esm/icons/activity.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$51 = {
		name: "activity",
		size: 24,
		node: [["path", {
			d: "M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2",
			key: "169zse"
		}]]
	};
	__iconData$51.node;
	var Activity = createLucideIcon(__iconData$51);
	// node_modules/lucide-react/dist/esm/icons/arrow-right.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$50 = {
		name: "arrow-right",
		size: 24,
		node: [["path", {
			d: "M5 12h14",
			key: "1ays0h"
		}], ["path", {
			d: "m12 5 7 7-7 7",
			key: "xquz4c"
		}]]
	};
	__iconData$50.node;
	var ArrowRight = createLucideIcon(__iconData$50);
	// node_modules/lucide-react/dist/esm/icons/arrow-up-right.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$49 = {
		name: "arrow-up-right",
		size: 24,
		node: [["path", {
			d: "M7 7h10v10",
			key: "1tivn9"
		}], ["path", {
			d: "M7 17 17 7",
			key: "1vkiza"
		}]]
	};
	__iconData$49.node;
	var ArrowUpRight = createLucideIcon(__iconData$49);
	// node_modules/lucide-react/dist/esm/icons/arrow-up.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$48 = {
		name: "arrow-up",
		size: 24,
		node: [["path", {
			d: "m5 12 7-7 7 7",
			key: "hav0vg"
		}], ["path", {
			d: "M12 19V5",
			key: "x0mq9r"
		}]]
	};
	__iconData$48.node;
	var ArrowUp = createLucideIcon(__iconData$48);
	// node_modules/lucide-react/dist/esm/icons/bot.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$47 = {
		name: "bot",
		size: 24,
		node: [
			["path", {
				d: "M12 8V4H8",
				key: "hb8ula"
			}],
			["rect", {
				width: "16",
				height: "12",
				x: "4",
				y: "8",
				rx: "2",
				key: "enze0r"
			}],
			["path", {
				d: "M2 14h2",
				key: "vft8re"
			}],
			["path", {
				d: "M20 14h2",
				key: "4cs60a"
			}],
			["path", {
				d: "M15 13v2",
				key: "1xurst"
			}],
			["path", {
				d: "M9 13v2",
				key: "rq6x2g"
			}]
		]
	};
	__iconData$47.node;
	var Bot = createLucideIcon(__iconData$47);
	// node_modules/lucide-react/dist/esm/icons/brain.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$46 = {
		name: "brain",
		size: 24,
		node: [
			["path", {
				d: "M12 18V5",
				key: "adv99a"
			}],
			["path", {
				d: "M15 13a4.17 4.17 0 0 1-3-4 4.17 4.17 0 0 1-3 4",
				key: "1e3is1"
			}],
			["path", {
				d: "M17.598 6.5A3 3 0 1 0 12 5a3 3 0 1 0-5.598 1.5",
				key: "1gqd8o"
			}],
			["path", {
				d: "M17.997 5.125a4 4 0 0 1 2.526 5.77",
				key: "iwvgf7"
			}],
			["path", {
				d: "M18 18a4 4 0 0 0 2-7.464",
				key: "efp6ie"
			}],
			["path", {
				d: "M19.967 17.483A4 4 0 1 1 12 18a4 4 0 1 1-7.967-.517",
				key: "1gq6am"
			}],
			["path", {
				d: "M6 18a4 4 0 0 1-2-7.464",
				key: "k1g0md"
			}],
			["path", {
				d: "M6.003 5.125a4 4 0 0 0-2.526 5.77",
				key: "q97ue3"
			}]
		]
	};
	__iconData$46.node;
	var Brain = createLucideIcon(__iconData$46);
	// node_modules/lucide-react/dist/esm/icons/briefcase.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$45 = {
		name: "briefcase",
		size: 24,
		node: [["path", {
			d: "M16 20V4a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v16",
			key: "jecpp"
		}], ["rect", {
			width: "20",
			height: "14",
			x: "2",
			y: "6",
			rx: "2",
			key: "i6l2r4"
		}]]
	};
	__iconData$45.node;
	var Briefcase = createLucideIcon(__iconData$45);
	// node_modules/lucide-react/dist/esm/icons/check.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$44 = {
		name: "check",
		size: 24,
		node: [["path", {
			d: "M20 6 9 17l-5-5",
			key: "1gmf2c"
		}]]
	};
	__iconData$44.node;
	var Check = createLucideIcon(__iconData$44);
	// node_modules/lucide-react/dist/esm/icons/chevron-down.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$43 = {
		name: "chevron-down",
		size: 24,
		node: [["path", {
			d: "m6 9 6 6 6-6",
			key: "qrunsl"
		}]]
	};
	__iconData$43.node;
	var ChevronDown = createLucideIcon(__iconData$43);
	// node_modules/lucide-react/dist/esm/icons/chevron-right.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$42 = {
		name: "chevron-right",
		size: 24,
		node: [["path", {
			d: "m9 18 6-6-6-6",
			key: "mthhwq"
		}]]
	};
	__iconData$42.node;
	var ChevronRight = createLucideIcon(__iconData$42);
	// node_modules/lucide-react/dist/esm/icons/chevron-up.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$41 = {
		name: "chevron-up",
		size: 24,
		node: [["path", {
			d: "m18 15-6-6-6 6",
			key: "153udz"
		}]]
	};
	__iconData$41.node;
	var ChevronUp = createLucideIcon(__iconData$41);
	// node_modules/lucide-react/dist/esm/icons/circle-check.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$40 = {
		name: "circle-check",
		size: 24,
		node: [["circle", {
			cx: "12",
			cy: "12",
			r: "10",
			key: "1mglay"
		}], ["path", {
			d: "m16 9-5.5 5.5L8 12",
			key: "xofnsj"
		}]],
		aliases: ["check-circle-2"]
	};
	__iconData$40.node;
	var CircleCheck = createLucideIcon(__iconData$40);
	// node_modules/lucide-react/dist/esm/icons/copy.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$39 = {
		name: "copy",
		size: 24,
		node: [["rect", {
			width: "14",
			height: "14",
			x: "8",
			y: "8",
			rx: "2",
			ry: "2",
			key: "17jyea"
		}], ["path", {
			d: "M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2",
			key: "zix9uf"
		}]]
	};
	__iconData$39.node;
	var Copy = createLucideIcon(__iconData$39);
	// node_modules/lucide-react/dist/esm/icons/corner-down-left.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$38 = {
		name: "corner-down-left",
		size: 24,
		node: [["path", {
			d: "M20 4v7a4 4 0 0 1-4 4H4",
			key: "6o5b7l"
		}], ["path", {
			d: "m9 10-5 5 5 5",
			key: "1kshq7"
		}]]
	};
	__iconData$38.node;
	var CornerDownLeft = createLucideIcon(__iconData$38);
	// node_modules/lucide-react/dist/esm/icons/external-link.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$37 = {
		name: "external-link",
		size: 24,
		node: [
			["path", {
				d: "M15 3h6v6",
				key: "1q9fwt"
			}],
			["path", {
				d: "M10 14 21 3",
				key: "gplh6r"
			}],
			["path", {
				d: "M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6",
				key: "a6xqqp"
			}]
		]
	};
	__iconData$37.node;
	var ExternalLink = createLucideIcon(__iconData$37);
	// node_modules/lucide-react/dist/esm/icons/file-text.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$36 = {
		name: "file-text",
		size: 24,
		node: [
			["path", {
				d: "M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z",
				key: "1oefj6"
			}],
			["path", {
				d: "M14 2v5a1 1 0 0 0 1 1h5",
				key: "wfsgrz"
			}],
			["path", {
				d: "M10 9H8",
				key: "b1mrlr"
			}],
			["path", {
				d: "M16 13H8",
				key: "t4e002"
			}],
			["path", {
				d: "M16 17H8",
				key: "z1uh3a"
			}]
		]
	};
	__iconData$36.node;
	var FileText = createLucideIcon(__iconData$36);
	// node_modules/lucide-react/dist/esm/icons/gauge.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$35 = {
		name: "gauge",
		size: 24,
		node: [["path", {
			d: "m12 14 4-4",
			key: "9kzdfg"
		}], ["path", {
			d: "M3.34 19a10 10 0 1 1 17.32 0",
			key: "19p75a"
		}]]
	};
	__iconData$35.node;
	var Gauge = createLucideIcon(__iconData$35);
	// node_modules/lucide-react/dist/esm/icons/git-merge.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$34 = {
		name: "git-merge",
		size: 24,
		node: [
			["circle", {
				cx: "18",
				cy: "18",
				r: "3",
				key: "1xkwt0"
			}],
			["circle", {
				cx: "6",
				cy: "6",
				r: "3",
				key: "1lh9wr"
			}],
			["path", {
				d: "M6 21V9a9 9 0 0 0 9 9",
				key: "7kw0sc"
			}]
		]
	};
	__iconData$34.node;
	var GitMerge = createLucideIcon(__iconData$34);
	// node_modules/lucide-react/dist/esm/icons/git-pull-request.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$33 = {
		name: "git-pull-request",
		size: 24,
		node: [
			["circle", {
				cx: "18",
				cy: "18",
				r: "3",
				key: "1xkwt0"
			}],
			["circle", {
				cx: "6",
				cy: "6",
				r: "3",
				key: "1lh9wr"
			}],
			["path", {
				d: "M13 6h3a2 2 0 0 1 2 2v7",
				key: "1yeb86"
			}],
			["line", {
				x1: "6",
				x2: "6",
				y1: "9",
				y2: "21",
				key: "rroup"
			}]
		]
	};
	__iconData$33.node;
	var GitPullRequest = createLucideIcon(__iconData$33);
	// node_modules/lucide-react/dist/esm/icons/heart-pulse.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$32 = {
		name: "heart-pulse",
		size: 24,
		node: [["path", {
			d: "M2 9.5a5.5 5.5 0 0 1 9.591-3.676.56.56 0 0 0 .818 0A5.49 5.49 0 0 1 22 9.5c0 2.29-1.5 4-3 5.5l-5.492 5.313a2 2 0 0 1-3 .019L5 15c-1.5-1.5-3-3.2-3-5.5",
			key: "mvr1a0"
		}], ["path", {
			d: "M3.22 13H9.5l.5-1 2 4.5 2-7 1.5 3.5h5.27",
			key: "auskq0"
		}]]
	};
	__iconData$32.node;
	var HeartPulse = createLucideIcon(__iconData$32);
	// node_modules/lucide-react/dist/esm/icons/house.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$31 = {
		name: "house",
		size: 24,
		node: [["path", {
			d: "M15 21v-8a1 1 0 0 0-1-1h-4a1 1 0 0 0-1 1v8",
			key: "5wwlr5"
		}], ["path", {
			d: "M3 10a2 2 0 0 1 .709-1.528l7-6a2 2 0 0 1 2.582 0l7 6A2 2 0 0 1 21 10v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z",
			key: "r6nss1"
		}]],
		aliases: ["home"]
	};
	__iconData$31.node;
	var House = createLucideIcon(__iconData$31);
	// node_modules/lucide-react/dist/esm/icons/info.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$30 = {
		name: "info",
		size: 24,
		node: [
			["circle", {
				cx: "12",
				cy: "12",
				r: "10",
				key: "1mglay"
			}],
			["path", {
				d: "M12 16v-4",
				key: "1dtifu"
			}],
			["path", {
				d: "M12 8h.01",
				key: "e9boi3"
			}]
		]
	};
	__iconData$30.node;
	var Info = createLucideIcon(__iconData$30);
	// node_modules/lucide-react/dist/esm/icons/keyboard.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$29 = {
		name: "keyboard",
		size: 24,
		node: [
			["path", {
				d: "M10 8h.01",
				key: "1r9ogq"
			}],
			["path", {
				d: "M12 12h.01",
				key: "1mp3jc"
			}],
			["path", {
				d: "M14 8h.01",
				key: "1primd"
			}],
			["path", {
				d: "M16 12h.01",
				key: "1l6xoz"
			}],
			["path", {
				d: "M18 8h.01",
				key: "emo2bl"
			}],
			["path", {
				d: "M6 8h.01",
				key: "x9i8wu"
			}],
			["path", {
				d: "M7 16h10",
				key: "wp8him"
			}],
			["path", {
				d: "M8 12h.01",
				key: "czm47f"
			}],
			["rect", {
				width: "20",
				height: "16",
				x: "2",
				y: "4",
				rx: "2",
				key: "18n3k1"
			}]
		]
	};
	__iconData$29.node;
	var Keyboard = createLucideIcon(__iconData$29);
	// node_modules/lucide-react/dist/esm/icons/layers.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$28 = {
		name: "layers",
		size: 24,
		node: [
			["path", {
				d: "M12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83z",
				key: "zw3jo"
			}],
			["path", {
				d: "M2 12a1 1 0 0 0 .58.91l8.6 3.91a2 2 0 0 0 1.65 0l8.58-3.9A1 1 0 0 0 22 12",
				key: "1wduqc"
			}],
			["path", {
				d: "M2 17a1 1 0 0 0 .58.91l8.6 3.91a2 2 0 0 0 1.65 0l8.58-3.9A1 1 0 0 0 22 17",
				key: "kqbvx6"
			}]
		],
		aliases: ["layers-3"]
	};
	__iconData$28.node;
	var Layers = createLucideIcon(__iconData$28);
	// node_modules/lucide-react/dist/esm/icons/list-plus.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$27 = {
		name: "list-plus",
		size: 24,
		node: [
			["path", {
				d: "M16 5H3",
				key: "m91uny"
			}],
			["path", {
				d: "M11 12H3",
				key: "51ecnj"
			}],
			["path", {
				d: "M16 19H3",
				key: "zzsher"
			}],
			["path", {
				d: "M18 9v6",
				key: "1twb98"
			}],
			["path", {
				d: "M21 12h-6",
				key: "bt1uis"
			}]
		]
	};
	__iconData$27.node;
	var ListPlus = createLucideIcon(__iconData$27);
	// node_modules/lucide-react/dist/esm/icons/loader-circle.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$26 = {
		name: "loader-circle",
		size: 24,
		node: [["path", {
			d: "M21 12a9 9 0 1 1-6.219-8.56",
			key: "13zald"
		}]],
		aliases: ["loader-2"]
	};
	__iconData$26.node;
	var LoaderCircle = createLucideIcon(__iconData$26);
	// node_modules/lucide-react/dist/esm/icons/monitor.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$25 = {
		name: "monitor",
		size: 24,
		node: [
			["rect", {
				width: "20",
				height: "14",
				x: "2",
				y: "3",
				rx: "2",
				key: "48i651"
			}],
			["line", {
				x1: "8",
				x2: "16",
				y1: "21",
				y2: "21",
				key: "1svkeh"
			}],
			["line", {
				x1: "12",
				x2: "12",
				y1: "17",
				y2: "21",
				key: "vw1qmm"
			}]
		]
	};
	__iconData$25.node;
	var Monitor = createLucideIcon(__iconData$25);
	// node_modules/lucide-react/dist/esm/icons/moon.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$24 = {
		name: "moon",
		size: 24,
		node: [["path", {
			d: "M20.985 12.486a9 9 0 1 1-9.473-9.472c.405-.022.617.46.402.803a6 6 0 0 0 8.268 8.268c.344-.215.825-.004.803.401",
			key: "kfwtm"
		}]]
	};
	__iconData$24.node;
	var Moon = createLucideIcon(__iconData$24);
	// node_modules/lucide-react/dist/esm/icons/octagon-alert.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$23 = {
		name: "octagon-alert",
		size: 24,
		node: [
			["path", {
				d: "M12 16h.01",
				key: "1drbdi"
			}],
			["path", {
				d: "M12 8v4",
				key: "1got3b"
			}],
			["path", {
				d: "M15.312 2a2 2 0 0 1 1.414.586l4.688 4.688A2 2 0 0 1 22 8.688v6.624a2 2 0 0 1-.586 1.414l-4.688 4.688a2 2 0 0 1-1.414.586H8.688a2 2 0 0 1-1.414-.586l-4.688-4.688A2 2 0 0 1 2 15.312V8.688a2 2 0 0 1 .586-1.414l4.688-4.688A2 2 0 0 1 8.688 2z",
				key: "1fd625"
			}]
		],
		aliases: ["alert-octagon"]
	};
	__iconData$23.node;
	var OctagonAlert = createLucideIcon(__iconData$23);
	// node_modules/lucide-react/dist/esm/icons/octagon-x.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$22 = {
		name: "octagon-x",
		size: 24,
		node: [
			["path", {
				d: "m15 9-6 6",
				key: "1uzhvr"
			}],
			["path", {
				d: "M2.586 16.726A2 2 0 0 1 2 15.312V8.688a2 2 0 0 1 .586-1.414l4.688-4.688A2 2 0 0 1 8.688 2h6.624a2 2 0 0 1 1.414.586l4.688 4.688A2 2 0 0 1 22 8.688v6.624a2 2 0 0 1-.586 1.414l-4.688 4.688a2 2 0 0 1-1.414.586H8.688a2 2 0 0 1-1.414-.586z",
				key: "2d38gg"
			}],
			["path", {
				d: "m9 9 6 6",
				key: "z0biqf"
			}]
		],
		aliases: ["x-octagon"]
	};
	__iconData$22.node;
	var OctagonX = createLucideIcon(__iconData$22);
	// node_modules/lucide-react/dist/esm/icons/panel-left.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$21 = {
		name: "panel-left",
		size: 24,
		node: [["rect", {
			width: "18",
			height: "18",
			x: "3",
			y: "3",
			rx: "2",
			key: "afitv7"
		}], ["path", {
			d: "M9 3v18",
			key: "fh3hqa"
		}]],
		aliases: ["sidebar"]
	};
	__iconData$21.node;
	var PanelLeft = createLucideIcon(__iconData$21);
	// node_modules/lucide-react/dist/esm/icons/pause.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$20 = {
		name: "pause",
		size: 24,
		node: [["rect", {
			x: "14",
			y: "3",
			width: "5",
			height: "18",
			rx: "1",
			key: "kaeet6"
		}], ["rect", {
			x: "5",
			y: "3",
			width: "5",
			height: "18",
			rx: "1",
			key: "1wsw3u"
		}]]
	};
	__iconData$20.node;
	var Pause = createLucideIcon(__iconData$20);
	// node_modules/lucide-react/dist/esm/icons/play.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$19 = {
		name: "play",
		size: 24,
		node: [["path", {
			d: "M5 5a2 2 0 0 1 3.008-1.728l11.997 6.998a2 2 0 0 1 .003 3.458l-12 7A2 2 0 0 1 5 19z",
			key: "10ikf1"
		}]]
	};
	__iconData$19.node;
	var Play = createLucideIcon(__iconData$19);
	// node_modules/lucide-react/dist/esm/icons/plus.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$18 = {
		name: "plus",
		size: 24,
		node: [["path", {
			d: "M5 12h14",
			key: "1ays0h"
		}], ["path", {
			d: "M12 5v14",
			key: "s699le"
		}]]
	};
	__iconData$18.node;
	var Plus = createLucideIcon(__iconData$18);
	// node_modules/lucide-react/dist/esm/icons/refresh-cw.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$17 = {
		name: "refresh-cw",
		size: 24,
		node: [
			["path", {
				d: "M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8",
				key: "v9h5vc"
			}],
			["path", {
				d: "M21 3v5h-5",
				key: "1q7to0"
			}],
			["path", {
				d: "M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16",
				key: "3uifl3"
			}],
			["path", {
				d: "M8 16H3v5",
				key: "1cv678"
			}]
		]
	};
	__iconData$17.node;
	var RefreshCw = createLucideIcon(__iconData$17);
	// node_modules/lucide-react/dist/esm/icons/repeat.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$16 = {
		name: "repeat",
		size: 24,
		node: [
			["path", {
				d: "m17 2 4 4-4 4",
				key: "nntrym"
			}],
			["path", {
				d: "M3 11v-1a4 4 0 0 1 4-4h14",
				key: "84bu3i"
			}],
			["path", {
				d: "m7 22-4-4 4-4",
				key: "1wqhfi"
			}],
			["path", {
				d: "M21 13v1a4 4 0 0 1-4 4H3",
				key: "1rx37r"
			}]
		]
	};
	__iconData$16.node;
	var Repeat = createLucideIcon(__iconData$16);
	// node_modules/lucide-react/dist/esm/icons/rotate-cw.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$15 = {
		name: "rotate-cw",
		size: 24,
		node: [["path", {
			d: "M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8",
			key: "1p45f6"
		}], ["path", {
			d: "M21 3v5h-5",
			key: "1q7to0"
		}]]
	};
	__iconData$15.node;
	var RotateCw = createLucideIcon(__iconData$15);
	// node_modules/lucide-react/dist/esm/icons/search.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$14 = {
		name: "search",
		size: 24,
		node: [["path", {
			d: "m21 21-4.34-4.34",
			key: "14j7rj"
		}], ["circle", {
			cx: "11",
			cy: "11",
			r: "8",
			key: "4ej97u"
		}]]
	};
	__iconData$14.node;
	var Search = createLucideIcon(__iconData$14);
	// node_modules/lucide-react/dist/esm/icons/send.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$13 = {
		name: "send",
		size: 24,
		node: [["path", {
			d: "M14.536 21.686a.5.5 0 0 0 .937-.024l6.5-19a.496.496 0 0 0-.635-.635l-19 6.5a.5.5 0 0 0-.024.937l7.93 3.18a2 2 0 0 1 1.112 1.11z",
			key: "1ffxy3"
		}], ["path", {
			d: "m21.854 2.147-10.94 10.939",
			key: "12cjpa"
		}]]
	};
	__iconData$13.node;
	var Send = createLucideIcon(__iconData$13);
	// node_modules/lucide-react/dist/esm/icons/shield-alert.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$12 = {
		name: "shield-alert",
		size: 24,
		node: [
			["path", {
				d: "M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z",
				key: "oel41y"
			}],
			["path", {
				d: "M12 8v4",
				key: "1got3b"
			}],
			["path", {
				d: "M12 16h.01",
				key: "1drbdi"
			}]
		]
	};
	__iconData$12.node;
	var ShieldAlert = createLucideIcon(__iconData$12);
	// node_modules/lucide-react/dist/esm/icons/shield-check.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$11 = {
		name: "shield-check",
		size: 24,
		node: [["path", {
			d: "M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z",
			key: "oel41y"
		}], ["path", {
			d: "m9 12 2 2 4-4",
			key: "dzmm74"
		}]]
	};
	__iconData$11.node;
	var ShieldCheck = createLucideIcon(__iconData$11);
	// node_modules/lucide-react/dist/esm/icons/shield-off.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$10 = {
		name: "shield-off",
		size: 24,
		node: [
			["path", {
				d: "m2 2 20 20",
				key: "1ooewy"
			}],
			["path", {
				d: "M5 5a1 1 0 0 0-1 1v7c0 5 3.5 7.5 7.67 8.94a1 1 0 0 0 .67.01c2.35-.82 4.48-1.97 5.9-3.71",
				key: "1jlk70"
			}],
			["path", {
				d: "M9.309 3.652A12.252 12.252 0 0 0 11.24 2.28a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1v7a9.784 9.784 0 0 1-.08 1.264",
				key: "18rp1v"
			}]
		]
	};
	__iconData$10.node;
	var ShieldOff = createLucideIcon(__iconData$10);
	// node_modules/lucide-react/dist/esm/icons/sliders-horizontal.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$9 = {
		name: "sliders-horizontal",
		size: 24,
		node: [
			["path", {
				d: "M10 5H3",
				key: "1qgfaw"
			}],
			["path", {
				d: "M12 19H3",
				key: "yhmn1j"
			}],
			["path", {
				d: "M14 3v4",
				key: "1sua03"
			}],
			["path", {
				d: "M16 17v4",
				key: "1q0r14"
			}],
			["path", {
				d: "M21 12h-9",
				key: "1o4lsq"
			}],
			["path", {
				d: "M21 19h-5",
				key: "1rlt1p"
			}],
			["path", {
				d: "M21 5h-7",
				key: "1oszz2"
			}],
			["path", {
				d: "M8 10v4",
				key: "tgpxqk"
			}],
			["path", {
				d: "M8 12H3",
				key: "a7s4jb"
			}]
		]
	};
	__iconData$9.node;
	var SlidersHorizontal = createLucideIcon(__iconData$9);
	// node_modules/lucide-react/dist/esm/icons/sparkles.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$8 = {
		name: "sparkles",
		size: 24,
		node: [
			["path", {
				d: "M11.017 2.814a1 1 0 0 1 1.966 0l1.051 5.558a2 2 0 0 0 1.594 1.594l5.558 1.051a1 1 0 0 1 0 1.966l-5.558 1.051a2 2 0 0 0-1.594 1.594l-1.051 5.558a1 1 0 0 1-1.966 0l-1.051-5.558a2 2 0 0 0-1.594-1.594l-5.558-1.051a1 1 0 0 1 0-1.966l5.558-1.051a2 2 0 0 0 1.594-1.594z",
				key: "1s2grr"
			}],
			["path", {
				d: "M20 2v4",
				key: "1rf3ol"
			}],
			["path", {
				d: "M22 4h-4",
				key: "gwowj6"
			}],
			["circle", {
				cx: "4",
				cy: "20",
				r: "2",
				key: "6kqj1y"
			}]
		],
		aliases: ["stars"]
	};
	__iconData$8.node;
	var Sparkles = createLucideIcon(__iconData$8);
	// node_modules/lucide-react/dist/esm/icons/square-check-big.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$7 = {
		name: "square-check-big",
		size: 24,
		node: [["path", {
			d: "M21 10.656V19a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h12.344",
			key: "2acyp4"
		}], ["path", {
			d: "m9 11 3 3L22 4",
			key: "1pflzl"
		}]],
		aliases: ["check-square"]
	};
	__iconData$7.node;
	var SquareCheckBig = createLucideIcon(__iconData$7);
	// node_modules/lucide-react/dist/esm/icons/square-kanban.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$6 = {
		name: "square-kanban",
		size: 24,
		node: [
			["rect", {
				width: "18",
				height: "18",
				x: "3",
				y: "3",
				rx: "2",
				key: "afitv7"
			}],
			["path", {
				d: "M8 7v7",
				key: "1x2jlm"
			}],
			["path", {
				d: "M12 7v4",
				key: "xawao1"
			}],
			["path", {
				d: "M16 7v9",
				key: "1hp2iy"
			}]
		],
		aliases: ["kanban-square"]
	};
	__iconData$6.node;
	var SquareKanban = createLucideIcon(__iconData$6);
	// node_modules/lucide-react/dist/esm/icons/sun.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$5 = {
		name: "sun",
		size: 24,
		node: [
			["circle", {
				cx: "12",
				cy: "12",
				r: "4",
				key: "4exip2"
			}],
			["path", {
				d: "M12 2v2",
				key: "tus03m"
			}],
			["path", {
				d: "M12 20v2",
				key: "1lh1kg"
			}],
			["path", {
				d: "m4.93 4.93 1.41 1.41",
				key: "149t6j"
			}],
			["path", {
				d: "m17.66 17.66 1.41 1.41",
				key: "ptbguv"
			}],
			["path", {
				d: "M2 12h2",
				key: "1t8f8n"
			}],
			["path", {
				d: "M20 12h2",
				key: "1q8mjw"
			}],
			["path", {
				d: "m6.34 17.66-1.41 1.41",
				key: "1m8zz5"
			}],
			["path", {
				d: "m19.07 4.93-1.41 1.41",
				key: "1shlcs"
			}]
		]
	};
	__iconData$5.node;
	var Sun = createLucideIcon(__iconData$5);
	// node_modules/lucide-react/dist/esm/icons/triangle-alert.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$4 = {
		name: "triangle-alert",
		size: 24,
		node: [
			["path", {
				d: "m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3",
				key: "wmoenq"
			}],
			["path", {
				d: "M12 9v4",
				key: "juzpu7"
			}],
			["path", {
				d: "M12 17h.01",
				key: "p32p05"
			}]
		],
		aliases: ["alert-triangle"]
	};
	__iconData$4.node;
	var TriangleAlert = createLucideIcon(__iconData$4);
	// node_modules/lucide-react/dist/esm/icons/trending-up.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$3 = {
		name: "trending-up",
		size: 24,
		node: [["path", {
			d: "M16 7h6v6",
			key: "box55l"
		}], ["path", {
			d: "m22 7-8.5 8.5-5-5L2 17",
			key: "1t1m79"
		}]]
	};
	__iconData$3.node;
	var TrendingUp = createLucideIcon(__iconData$3);
	// node_modules/lucide-react/dist/esm/icons/wallet.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$2 = {
		name: "wallet",
		size: 24,
		node: [["path", {
			d: "M19 7V4a1 1 0 0 0-1-1H5a2 2 0 0 0 0 4h15a1 1 0 0 1 1 1v4h-3a2 2 0 0 0 0 4h3a1 1 0 0 0 1-1v-2a1 1 0 0 0-1-1",
			key: "18etb6"
		}], ["path", {
			d: "M3 5v14a2 2 0 0 0 2 2h15a1 1 0 0 0 1-1v-4",
			key: "xoc0q4"
		}]]
	};
	__iconData$2.node;
	var Wallet = createLucideIcon(__iconData$2);
	// node_modules/lucide-react/dist/esm/icons/wifi-off.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData$1 = {
		name: "wifi-off",
		size: 24,
		node: [
			["path", {
				d: "M12 20h.01",
				key: "zekei9"
			}],
			["path", {
				d: "M8.5 16.429a5 5 0 0 1 7 0",
				key: "1bycff"
			}],
			["path", {
				d: "M5 12.859a10 10 0 0 1 5.17-2.69",
				key: "1dl1wf"
			}],
			["path", {
				d: "M19 12.859a10 10 0 0 0-2.007-1.523",
				key: "4k23kn"
			}],
			["path", {
				d: "M2 8.82a15 15 0 0 1 4.177-2.643",
				key: "1grhjp"
			}],
			["path", {
				d: "M22 8.82a15 15 0 0 0-11.288-3.764",
				key: "z3jwby"
			}],
			["path", {
				d: "m2 2 20 20",
				key: "1ooewy"
			}]
		]
	};
	__iconData$1.node;
	var WifiOff = createLucideIcon(__iconData$1);
	// node_modules/lucide-react/dist/esm/icons/x.mjs
	/**
	* @license lucide-react v1.52.0 - ISC
	*
	* This source code is licensed under the ISC license.
	* See the LICENSE file in the root directory of this source tree.
	*/
	var __iconData = {
		name: "x",
		size: 24,
		node: [["path", {
			d: "M18 6 6 18",
			key: "1bl5f8"
		}], ["path", {
			d: "m6 6 12 12",
			key: "d8bk6v"
		}]]
	};
	__iconData.node;
	var X = createLucideIcon(__iconData);
	// \0desk:cn.mjs
	var cn = DeskLibs.named["cn"].cn;
	// src/lib/format.ts
	var TONES = {
		success: [
			"HEALTHY",
			"ACTIVE",
			"AVAILABLE",
			"DONE",
			"APPROVED",
			"SUCCEEDED",
			"RESOLVED",
			"CLEAR",
			"VERIFIED",
			"SLEEPING"
		],
		info: [
			"RUNNING",
			"READY",
			"QUEUED",
			"IN_PROGRESS",
			"STARTED",
			"REVIEW"
		],
		warning: [
			"WAITING",
			"NEEDS_APPROVAL",
			"WAITING_APPROVAL",
			"WAITING_EXTERNAL",
			"STALLED",
			"PAUSED",
			"QUOTA_EXHAUSTED",
			"RATE_LIMITED",
			"AUTH_REQUIRED",
			"DEGRADED",
			"STALE",
			"INVESTIGATING",
			"MEDIUM",
			"SEV2",
			"SEV3",
			"ESCALATED",
			"UNKNOWN",
			"MAINTENANCE",
			"EXPERIMENT",
			"OPEN"
		],
		danger: [
			"FAILED",
			"BLOCKED",
			"STOPPED",
			"BROKEN",
			"METERED_BLOCKED",
			"CRITICAL",
			"HIGH",
			"SEV0",
			"SEV1",
			"FAILING"
		]
	};
	var toneOf = (v) => Object.keys(TONES).find((k) => TONES[k].includes(String(v))) ?? "neutral";
	var LABEL$2 = {
		QUOTA_EXHAUSTED: "Subscription limit reached",
		RATE_LIMITED: "Rate limited",
		AUTH_REQUIRED: "Login required",
		METERED_BLOCKED: "Metered key blocked",
		WAITING_EXTERNAL: "Waiting on external",
		WAITING_APPROVAL: "Awaiting approval",
		NEEDS_APPROVAL: "Needs approval",
		IN_PROGRESS: "In progress",
		NOT_STARTED: "Not started",
		NO_DATA: "No data",
		SLEEPING: "Idle",
		STALE: "Stale"
	};
	var humanizeTokens = (text) => text.replace(/(?<![\w-])[A-Z][A-Z_]{2,}(?![\w-])/g, (w) => humanize(w));
	var humanize = (v) => {
		if (LABEL$2[String(v)]) return LABEL$2[String(v)];
		const t = String(v ?? "").replace(/_/g, " ").toLowerCase();
		return /^sev\d|^p\d$/.test(t) ? t.toUpperCase() : t.charAt(0).toUpperCase() + t.slice(1);
	};
	var metricName = (m) => m.label || m.metric.replaceAll("_", " ");
	var when = (v) => v ? new Date(v).toLocaleString([], {
		dateStyle: "medium",
		timeStyle: "short"
	}) : "No data yet";
	function ago(v) {
		if (!v) return "—";
		const t = Math.max(0, (Date.now() - new Date(v).getTime()) / 1e3);
		return t < 60 ? `${Math.round(t)}s` : t < 3600 ? `${Math.floor(t / 60)}m` : t < 86400 ? `${Math.floor(t / 3600)}h ${Math.floor(t % 3600 / 60)}m` : `${Math.floor(t / 86400)}d ${Math.floor(t % 86400 / 3600)}h`;
	}
	function duration(a, b) {
		if (!a || !b) return "—";
		const t = (new Date(b).getTime() - new Date(a).getTime()) / 1e3;
		return t < 60 ? `${Math.round(t)}s` : t < 3600 ? `${Math.floor(t / 60)}m ${Math.round(t % 60)}s` : `${Math.floor(t / 3600)}h ${Math.floor(t % 3600 / 60)}m`;
	}
	var fmtNum = (v) => Math.abs(v) >= 1e6 ? (v / 1e6).toFixed(1) + "M" : Math.abs(v) >= 1e3 ? (v / 1e3).toFixed(1) + "k" : String(Math.round(v * 100) / 100);
	var usd = (v) => v == null ? "No data yet" : `$${Number(v).toFixed(2)}`;
	var CLOSED = [
		"DONE",
		"CANCELLED",
		"IDEA",
		"BACKLOG"
	];
	var isOpen$1 = (t) => !CLOSED.includes(t.status);
	var WIN_ORDER = [
		"7d",
		"72h",
		"24h",
		""
	];
	function subjects(metrics) {
		const by = new Map();
		for (const m of metrics) {
			if (!by.has(m.subject)) by.set(m.subject, {
				label: m.label || m.subject,
				rows: []
			});
			by.get(m.subject).rows.push(m);
		}
		return [...by.values()].map((g) => {
			const win = WIN_ORDER.find((w) => g.rows.some((r) => r.window === w)) ?? g.rows[0].window;
			const at = g.rows.filter((r) => r.window === win);
			const head = at.find((r) => r.metric === "views") ?? at[0];
			return {
				label: g.label,
				win,
				head,
				rest: at.filter((r) => r !== head),
				latest: g.rows.map((r) => r.observed_at).sort().at(-1)
			};
		});
	}
	function capacity(name, w) {
		const c = w.cooldown?.[name];
		const live = c && new Date(c.until) > new Date();
		const health = live ? c.health : w.providers?.[name];
		const until = live ? ` · until ${new Date(c.until).toLocaleTimeString([], {
			hour: "2-digit",
			minute: "2-digit",
			hour12: false
		})}` : "";
		return {
			health,
			text: {
				AVAILABLE: "Live model response verified",
				CREDENTIALS_CONFIGURED: "Credentials configured · live access unverified",
				QUOTA_EXHAUSTED: "Subscription limit · waiting for reset" + until,
				RATE_LIMITED: "Rate limited · cooling down" + until,
				AUTH_REQUIRED: "Login required",
				METERED_BLOCKED: "Metered key blocked",
				DISABLED: "Disabled",
				BROKEN: "Not working"
			}[health ?? ""] ?? (health || "No data yet")
		};
	}
	var REVENUE_SOURCE = "polar-api";
	var reading = (u, metric, window = "", source = REVENUE_SOURCE) => u?.metrics.find((m) => m.metric === metric && m.window === window && m.source === source);
	// src/lib/reconciler.ts
	var isObj$1 = (v) => typeof v === "object" && v !== null && !Array.isArray(v);
	var count$2 = (v) => Number.isInteger(v) && v >= 0 ? v : null;
	function time(v, now) {
		if (typeof v !== "string" || !/(Z|[+-]\d\d:\d\d)$/.test(v)) return null;
		const t = Date.parse(v);
		return Number.isFinite(t) && t <= now ? v : null;
	}
	function since(at, now) {
		const m = Math.max(0, Math.floor((now - Date.parse(at)) / 6e4));
		return m < 60 ? `${m}m` : m < 1440 ? `${Math.floor(m / 60)}h ${m % 60}m` : `${Math.floor(m / 1440)}d ${Math.floor(m % 1440 / 60)}h`;
	}
	function serverNow(generatedAt, fallback = Date.now()) {
		if (typeof generatedAt !== "string" || !/(Z|[+-]\d\d:\d\d)$/.test(generatedAt)) return fallback;
		const t = Date.parse(generatedAt);
		return Number.isFinite(t) ? t : fallback;
	}
	function reconcilerFresh(raw, now) {
		if (!raw || raw.freshness !== "VERIFIED") return false;
		const cadence = typeof raw.expected_cadence_s === "number" && raw.expected_cadence_s > 0 ? raw.expected_cadence_s : null;
		const at = typeof raw.last_attempt_at === "string" ? Date.parse(raw.last_attempt_at) : NaN;
		return cadence === null || Number.isFinite(at) && now - at <= 3 * cadence * 1e3;
	}
	function reconcilerView(raw, now = Date.now(), paused = false) {
		const unknown = (detail, cadence = null) => ({
			label: "UNKNOWN",
			tone: "neutral",
			detail,
			last: null,
			cadence
		});
		if (paused) return {
			label: "PAUSED",
			tone: "warning",
			detail: "Business reconciler / scheduler is paused",
			last: isObj$1(raw) ? time(raw.last_attempt_at, now) : null,
			cadence: null
		};
		if (!isObj$1(raw)) return unknown("No execution evidence from this API (older API or unreadable response)");
		const cadenceS = count$2(raw.expected_cadence_s);
		const cadence = cadenceS && cadenceS % 60 === 0 ? `Every ${cadenceS / 60} min` : null;
		const outcome = raw.outcome;
		if (outcome === "NO_EVIDENCE") return unknown("No recorded invocation yet", cadence);
		if (outcome === "MALFORMED") return unknown("Malformed execution evidence; nothing is proven", cadence);
		if (typeof outcome !== "string" || ![
			"STARTED",
			"UNFINISHED",
			"COMPLETED",
			"RAISED"
		].includes(outcome)) return unknown("Unrecognised execution evidence; nothing is proven", cadence);
		const last = time(raw.last_attempt_at, now);
		if (!last) return unknown("Execution evidence without a valid attempt time; nothing is proven", cadence);
		const completed = time(raw.last_completed_at, now);
		const tasks = count$2(raw.tasks_created);
		const goalErrors = count$2(raw.goal_errors);
		const error = typeof raw.error === "string" && raw.error ? raw.error : null;
		const previous = completed && completed !== last ? `previous completion ${since(completed, now)} ago` : "no earlier completion";
		const fresh = reconcilerFresh(raw, now);
		const view = (label, tone, parts) => ({
			label,
			tone,
			detail: parts.filter(Boolean).join(" · "),
			last,
			cadence
		});
		if (outcome === "RAISED") return view("FAILED", "danger", [`Invocation raised ${error ?? "an error"}`, previous]);
		if (raw.per_goal_outcome === "FAILED") return view("FAILED", "danger", [`Invocation finished with ${goalErrors ?? "unknown"} goal error(s)`, tasks === null ? "tasks created unknown" : `${tasks} task(s) created`]);
		if (outcome === "UNFINISHED") return view("UNFINISHED", "warning", ["Invocation started but did not complete", previous]);
		if (outcome === "STARTED") return view("STARTED", "info", [`Invocation in progress, started ${since(last, now)} ago`, previous]);
		if (!completed) return unknown("Completion claimed without a valid completion time; nothing is proven", cadence);
		const goals = count$2(raw.goals_total);
		const perGoal = raw.per_goal_outcome === "OK" && goals !== null && goalErrors === 0 ? `${goals} active goal(s) examined without error` : "per-goal outcome unknown";
		const facts = [tasks === null ? "tasks created unknown" : `${tasks} task(s) created`, perGoal];
		if (!fresh) return view("STALE", "warning", [`Evidence is stale: last attempt ${since(last, now)} ago, completed ${since(completed, now)} ago`, ...facts]);
		return view("COMPLETED", "info", [`Invocation completed ${since(completed, now)} ago`, ...facts]);
	}
	// src/lib/operating.ts
	var plural$1 = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
	var count$1 = (d, states) => d.tasks.filter((t) => states.includes(t.status)).length;
	function ageText(iso, now) {
		if (!iso) return null;
		const s = Math.max(0, (now - new Date(iso).getTime()) / 1e3);
		return s < 90 ? `${Math.round(s)}s ago` : s < 5400 ? `${Math.round(s / 60)}m ago` : s < 172800 ? `${Math.round(s / 3600)}h ago` : `${Math.round(s / 86400)}d ago`;
	}
	var HEARTBEAT_STALE_MS = 6e5;
	function vitals(d, now) {
		const w0 = d.worker;
		const silent = !!w0?.heartbeat_at && now - Date.parse(w0.heartbeat_at) > 6e5;
		const w = w0 && silent && [
			"HEALTHY",
			"DEGRADED",
			"PAUSED"
		].includes(w0.status) ? {
			...w0,
			status: "STALE"
		} : w0;
		const heartbeat = ageText(w?.heartbeat_at, now);
		const automation = d.control.agents_paused ? {
			key: "automation",
			label: "Automation",
			value: "Paused by you",
			tone: "warning",
			page: "automation"
		} : !w || w.status === "NO_DATA" ? {
			key: "automation",
			label: "Automation",
			value: "Not reported",
			tone: "warning",
			page: "automation"
		} : w.status === "HEALTHY" ? {
			key: "automation",
			label: "Automation",
			value: heartbeat ? `Running · ${heartbeat}` : "Running",
			tone: "success",
			page: "automation"
		} : w.status === "STALE" ? {
			key: "automation",
			label: "Automation",
			value: heartbeat ? `Stopped · last seen ${heartbeat}` : "Stopped",
			tone: "danger",
			page: "automation"
		} : {
			key: "automation",
			label: "Automation",
			value: w.status === "DEGRADED" ? "No usable provider" : w.status.toLowerCase(),
			tone: "warning",
			page: "automation"
		};
		const severe = d.incidents.filter((i) => ["SEV0", "SEV1"].includes(i.severity)).length;
		const unverified = !w || w.status === "NO_DATA";
		const incidents = d.incidents.length ? {
			key: "incidents",
			label: "Incidents",
			value: severe ? `${d.incidents.length} open · ${severe} SEV0–1` : `${d.incidents.length} open`,
			tone: severe ? "danger" : "warning",
			page: "incidents"
		} : {
			key: "incidents",
			label: "Incidents",
			value: unverified ? "None recorded · unverified" : "None open",
			tone: unverified ? "warning" : "success",
			page: "incidents"
		};
		const b = d.health.backup;
		const backups = !b ? {
			key: "backups",
			label: "Backups",
			value: "Never recorded",
			tone: "danger",
			page: "health"
		} : !b.ok ? {
			key: "backups",
			label: "Backups",
			value: `Last run failed · ${ageText(b.at, now)}`,
			tone: "danger",
			page: "health"
		} : !(b.verified ?? b.integrity_verified) ? {
			key: "backups",
			label: "Backups",
			value: `Not verified · ${ageText(b.at, now)}`,
			tone: "warning",
			page: "health"
		} : {
			key: "backups",
			label: "Backups",
			value: `Verified · ${ageText(b.at, now)}`,
			tone: "success",
			page: "health"
		};
		const s = servicesCheck(d);
		return [
			automation,
			incidents,
			backups,
			{
				key: "services",
				label: "Services",
				value: s.value,
				tone: s.tone,
				page: "health"
			}
		];
	}
	function operating(d, opts) {
		const needs = Array.isArray(d.needs_you) ? d.needs_you : null;
		const critical = needs?.filter((n) => n.level === "critical").length ?? 0;
		const running = count$1(d, ["IN_PROGRESS"]);
		const next = count$1(d, ["READY", "QUEUED"]);
		const stopped = count$1(d, ["BLOCKED", "FAILED"]);
		const review = count$1(d, ["REVIEW"]);
		const approvals = d.approvals.length;
		const awaiting = count$1(d, ["WAITING_APPROVAL"]);
		const v = vitals(d, opts.now);
		const automationDown = v[0].tone === "danger" || v[0].tone === "warning" && !d.control.agents_paused;
		const summary = [
			{ text: running ? `${plural$1(running, "task")} in progress` : "nothing executing" },
			...next ? [{ text: `${next} up next` }] : [],
			...stopped ? [{
				text: `${stopped} blocked or failed`,
				tone: "danger"
			}] : [],
			...review ? [{ text: `${review} in review` }] : [],
			...approvals ? [{
				text: `${plural$1(approvals, "approval")} waiting`,
				tone: "warning"
			}] : [],
			...awaiting ? [{
				text: `${plural$1(awaiting, "task")} awaiting approval`,
				tone: "warning"
			}] : [],
			...approvals || awaiting ? [] : [{ text: "no approvals waiting" }],
			d.incidents.length ? {
				text: `${plural$1(d.incidents.length, "open incident")}`,
				tone: v[1].tone
			} : { text: v[1].value.toLowerCase().replace("none open", "no open incidents") }
		];
		const review_n = (n) => ({
			label: `Review ${plural$1(n, "item")}`,
			target: { page: "approvals" }
		});
		let level, headline, tone, primary;
		if (opts.stale) {
			level = "stale";
			tone = "warning";
			headline = "Showing last known data";
			primary = {
				label: "Refresh",
				target: { page: "refresh" }
			};
		} else if (critical) {
			level = "critical";
			tone = "danger";
			headline = `${plural$1(critical, "critical issue")} ${critical === 1 ? "needs" : "need"} you`;
			primary = review_n(needs.length);
		} else if (needs?.length) {
			level = "decision";
			tone = "warning";
			headline = `${plural$1(needs.length, "item")} ${needs.length === 1 ? "needs" : "need"} your decision`;
			primary = review_n(needs.length);
		} else if (d.control.agents_paused) {
			level = "paused";
			tone = "warning";
			headline = "Agent execution is paused";
			primary = {
				label: "Review automation",
				target: { page: "automation" }
			};
		} else if (automationDown) {
			level = "degraded";
			tone = v[0].tone;
			headline = v[0].tone === "danger" ? "Automation has stopped" : "Automation is not verified";
			primary = {
				label: "Check automation",
				target: { page: "automation" }
			};
		} else if (stopped) {
			level = "blocked";
			tone = "warning";
			headline = `${plural$1(stopped, "task")} ${stopped === 1 ? "is" : "are"} stuck`;
			primary = {
				label: "Open stuck work",
				target: {
					page: "tasks",
					key: "attention"
				}
			};
		} else if (needs === null) {
			level = "degraded";
			tone = "warning";
			headline = "Attention queue not reported";
			primary = {
				label: "Open approvals",
				target: { page: "approvals" }
			};
		} else if (v.slice(1).some((x) => x.tone !== "success")) {
			const bad = v.slice(1).find((x) => x.tone === "danger") ?? v.slice(1).find((x) => x.tone !== "success");
			level = "degraded";
			tone = bad.tone;
			headline = bad.key === "incidents" ? d.incidents.length ? `${plural$1(d.incidents.length, "incident")} open` : "Incidents not verified" : bad.key === "services" ? `Services: ${bad.value}` : "Backups are not verified";
			primary = {
				label: bad.key === "incidents" ? "Open incidents" : bad.key === "services" ? "Check services" : "Check backups",
				target: { page: bad.page }
			};
		} else {
			level = "normal";
			tone = "success";
			headline = running ? "Operating normally" : "Operating normally · idle";
			primary = {
				label: "Brief the CEO",
				target: "brief"
			};
		}
		return {
			level,
			tone,
			headline,
			summary,
			primary,
			vitals: v
		};
	}
	function byUrgency(checks) {
		const rank = {
			danger: 0,
			warning: 1,
			neutral: 2,
			info: 3,
			success: 4
		};
		return {
			problems: checks.filter((c) => c.tone !== "success").sort((a, b) => rank[a.tone] - rank[b.tone]),
			verified: checks.filter((c) => c.tone === "success")
		};
	}
	function healthSummary(checks) {
		const open = checks.filter((c) => c.tone !== "success");
		if (!checks.length) return {
			tone: "neutral",
			text: "No checks reported",
			open
		};
		if (!open.length) return {
			tone: "success",
			text: `All ${checks.length} checks verified`,
			open
		};
		return {
			tone: open.some((c) => c.tone === "danger") ? "danger" : "warning",
			open,
			text: `${open.length} of ${checks.length} not verified · ${open.map((c) => c.label).join(", ")}`
		};
	}
	function systemChecks(d, now) {
		const [automation, incidents, backups] = vitals(d, now);
		const w = d.worker;
		const providers = Object.entries(w?.providers ?? {});
		const bad = providers.filter(([, h]) => h !== "AVAILABLE");
		const rec = d.reconciler_execution;
		const restore = d.health.last_restore;
		const drift = d.runtime?.drift ?? null;
		const r = d.health.resources;
		const resourceAge = r.at ? (now - new Date(r.at).getTime()) / 6e4 : null;
		const peak = Math.max(...[
			r.cpu_percent,
			r.ram_percent,
			r.disk_percent
		].filter((v) => v != null), -1);
		return [
			{
				key: "api",
				label: "Desk API",
				value: "Answering",
				tone: "success",
				detail: `This snapshot was generated ${ageText(d.generated_at, now) ?? "just now"}`
			},
			{
				...automation,
				detail: w?.last_success_at ? `Last useful run ${ageText(w.last_success_at, now)}` : "No successful run recorded"
			},
			!providers.length ? {
				key: "providers",
				label: "Agent providers",
				value: "Not reported",
				tone: "warning",
				detail: "The worker has not reported provider health",
				page: "automation"
			} : bad.length ? {
				key: "providers",
				label: "Agent providers",
				value: `${bad.length} of ${providers.length} unavailable`,
				tone: "warning",
				detail: bad.map(([n, h]) => `${n}: ${h.toLowerCase().replaceAll("_", " ")}`).join(" · "),
				page: "automation"
			} : {
				key: "providers",
				label: "Agent providers",
				value: "All available",
				tone: "success",
				detail: providers.map(([n]) => n).join(" · "),
				page: "automation"
			},
			d.control.agents_paused ? {
				key: "reconciler",
				label: "Business reconciler",
				value: "PAUSED",
				tone: "warning",
				detail: "Business reconciler / scheduler is paused",
				page: "automation"
			} : !rec ? {
				key: "reconciler",
				label: "Business reconciler",
				value: "Not reported",
				tone: "warning",
				detail: "This API version does not report it",
				page: "automation"
			} : reconcilerFresh(rec, now) && rec.outcome === "COMPLETED" ? {
				key: "reconciler",
				label: "Business reconciler",
				value: rec.per_goal_outcome === "FAILED" ? "Ran with goal errors" : "Running",
				tone: rec.per_goal_outcome === "FAILED" ? "warning" : "success",
				detail: `Last completed ${ageText(rec.last_completed_at, now) ?? "unknown"}`,
				page: "automation"
			} : {
				key: "reconciler",
				label: "Business reconciler",
				value: rec.freshness === "STALE" || rec.freshness === "VERIFIED" && rec.outcome === "COMPLETED" ? "Stale" : "No evidence",
				tone: "warning",
				detail: `${rec.outcome.toLowerCase().replaceAll("_", " ")} · last attempt ${ageText(rec.last_attempt_at, now) ?? "never"}`,
				page: "automation"
			},
			servicesCheck(d),
			{
				...incidents,
				detail: d.incidents.length ? d.incidents.slice(0, 2).map((i) => `${i.severity} ${i.title}`).join(" · ") : "Recorded by the watchdog"
			},
			{
				...backups,
				detail: d.health.backup ? `Target ${d.health.backup.target}` : "Nothing proves a restorable copy exists"
			},
			!restore ? {
				key: "restore",
				label: "Restore test",
				value: "Never run",
				tone: "danger",
				detail: "A backup is only proven by restoring it",
				page: "health"
			} : {
				key: "restore",
				label: "Restore test",
				value: !restore.ok ? "Failed" : restore.integrity_verified ? "Passed" : "Unverified",
				tone: !restore.ok ? "danger" : restore.integrity_verified ? "success" : "warning",
				detail: `${restore.target} · ${ageText(restore.at, now)}`,
				page: "health"
			},
			drift === null ? {
				key: "deploy",
				label: "Deployed version",
				value: "Not reported",
				tone: "warning",
				detail: "Runtime facts are missing from this API",
				page: "automation"
			} : drift.length ? {
				key: "deploy",
				label: "Deployed version",
				value: `${drift.length} mismatch${drift.length === 1 ? "" : "es"}`,
				tone: "warning",
				detail: drift[0],
				page: "automation"
			} : {
				key: "deploy",
				label: "Deployed version",
				value: "API, worker and schema agree",
				tone: "success",
				detail: `API ${d.runtime?.api.git_sha?.slice(0, 7) ?? "unknown"}`,
				page: "automation"
			},
			resourceAge === null ? {
				key: "host",
				label: "Host",
				value: "No reading",
				tone: "warning",
				detail: "The watchdog has not persisted host metrics"
			} : {
				key: "host",
				label: "Host",
				value: resourceAge > 30 ? "Stale reading" : peak >= 90 ? `${peak}% used` : "Within limits",
				tone: resourceAge > 30 || peak >= 75 ? "warning" : "success",
				detail: `CPU ${r.cpu_percent ?? "—"}% · memory ${r.ram_percent ?? "—"}% · disk ${r.disk_percent ?? "—"}% · ${ageText(r.at, now)}`
			}
		];
	}
	function servicesCheck(d) {
		const s = d.health.services;
		const verified = s.filter((x) => x.last_verified);
		const down = verified.filter((x) => ["FAILING", "STOPPED"].includes(x.status));
		const degraded = verified.filter((x) => ["DEGRADED", "UNKNOWN"].includes(x.status));
		const unverified = s.length - verified.length;
		if (!s.length) return {
			key: "services",
			label: "Services",
			value: "None registered",
			tone: "warning",
			detail: "The service registry is empty",
			page: "health"
		};
		if (down.length) return {
			key: "services",
			label: "Services",
			value: `${down.length} down`,
			tone: "danger",
			detail: down.map((x) => `${x.name}: ${x.status.toLowerCase()}`).join(" · "),
			page: "health"
		};
		if (degraded.length || unverified) return {
			key: "services",
			label: "Services",
			value: degraded.length ? `${degraded.length} degraded` : `${unverified} not verified`,
			tone: "warning",
			detail: [...degraded.map((x) => x.name), ...unverified ? [`${unverified} never verified`] : []].join(" · "),
			page: "health"
		};
		return {
			key: "services",
			label: "Services",
			value: `All ${s.length} active`,
			tone: "success",
			detail: "Each verified by the watchdog",
			page: "health"
		};
	}
	// src/lib/theme.ts
	var KEY$1 = "founder-desk-theme";
	var media = matchMedia("(prefers-color-scheme: light)");
	function storedTheme() {
		try {
			const v = localStorage.getItem(KEY$1);
			return v === "light" || v === "dark" ? v : "system";
		} catch {
			return "system";
		}
	}
	var resolved = (t) => t === "system" ? media.matches ? "light" : "dark" : t;
	function applyTheme(t) {
		const mode = resolved(t);
		document.documentElement.classList.toggle("dark", mode === "dark");
		document.documentElement.style.colorScheme = mode;
		const color = document.querySelector("meta[name=\"theme-color\"]");
		if (color) color.content = mode === "dark" ? "#11151b" : "#f8f9fb";
	}
	function useTheme() {
		const [theme, setThemeState] = (0, import__desk_react.useState)(storedTheme);
		const [, rerender] = (0, import__desk_react.useState)(0);
		(0, import__desk_react.useEffect)(() => {
			applyTheme(theme);
			if (theme !== "system") return;
			const onChange = () => {
				applyTheme("system");
				rerender((n) => n + 1);
			};
			media.addEventListener("change", onChange);
			return () => media.removeEventListener("change", onChange);
		}, [theme]);
		const setTheme = (t) => {
			try {
				if (t === "system") localStorage.removeItem(KEY$1);
				else localStorage.setItem(KEY$1, t);
			} catch {}
			setThemeState(t);
		};
		return {
			theme,
			setTheme,
			resolved: resolved(theme)
		};
	}
	// src/lib/nav.ts
	var PAGES = [
		"overview",
		"approvals",
		"tasks",
		"agents",
		"projects",
		"project",
		"finance",
		"growth",
		"health",
		"incidents",
		"automation",
		"stage-c",
		"activity",
		"memory"
	];
	var ALIASES = {
		needs: "approvals",
		home: "overview",
		system: "health",
		work: "tasks"
	};
	function resolvePage(raw) {
		if (PAGES.includes(raw)) return raw;
		return ALIASES[raw] ?? null;
	}
	var SECTIONS = [
		{
			key: "home",
			label: "Home",
			home: "overview",
			tabs: [
				"overview",
				"approvals",
				"projects",
				"finance",
				"growth"
			],
			shortcut: "h"
		},
		{
			key: "work",
			label: "Work",
			home: "tasks",
			tabs: [
				"tasks",
				"agents",
				"automation",
				"stage-c",
				"activity"
			],
			shortcut: "w"
		},
		{
			key: "system",
			label: "System",
			home: "health",
			tabs: [
				"health",
				"incidents",
				"memory"
			],
			shortcut: "s"
		}
	];
	var PAGE_LABEL = {
		overview: "Overview",
		approvals: "Approvals",
		tasks: "Tasks",
		agents: "Agents",
		projects: "Portfolio",
		project: "Project",
		finance: "Finance",
		growth: "Growth",
		health: "Status",
		incidents: "Incidents",
		automation: "Automation",
		"stage-c": "Stage C",
		activity: "Activity",
		memory: "Memory"
	};
	var pageTitle = (p) => ({ health: "System status" })[p] ?? PAGE_LABEL[p];
	function sectionOf(page) {
		if (page === "project") return SECTIONS.find((s) => s.key === "home");
		return SECTIONS.find((s) => s.home === page || s.tabs.includes(page)) ?? SECTIONS[0];
	}
	// src/lib/lifecycle.ts
	var QUEUED = [
		"READY",
		"QUEUED",
		"BACKLOG",
		"IDEA"
	];
	var STOPPED$1 = [
		"BLOCKED",
		"FAILED",
		"CANCELLED",
		"WAITING_APPROVAL",
		"WAITING_EXTERNAL"
	];
	function commandLifecycle(status, accepted) {
		if (!accepted) return {
			step: "accepted",
			label: "Sending",
			detail: "Waiting for the API to accept the command",
			tone: "neutral"
		};
		if (status === void 0) return {
			step: "unknown",
			label: "Status unknown",
			detail: "The task is not in the Desk's recent task list; open it to check",
			tone: "neutral"
		};
		if (QUEUED.includes(status)) return {
			step: "queued",
			label: "Queued",
			detail: "Task created; no agent has started it yet",
			tone: "neutral"
		};
		if (status === "IN_PROGRESS") return {
			step: "running",
			label: "Agent executing",
			detail: "An agent has started this task; not finished",
			tone: "info"
		};
		if (status === "REVIEW") return {
			step: "finished",
			label: "Awaiting review",
			detail: "The agent finished; the result is not accepted until reviewed",
			tone: "warning"
		};
		if (status === "DONE") return {
			step: "done",
			label: "Done",
			detail: "Closed as done; check the task for its evidence",
			tone: "neutral"
		};
		if (STOPPED$1.includes(status)) return {
			step: "stopped",
			label: status === "CANCELLED" ? "Cancelled" : "Stopped",
			detail: `Task is ${status.toLowerCase().replaceAll("_", " ")}`,
			tone: status === "FAILED" || status === "BLOCKED" ? "danger" : "warning"
		};
		return {
			step: "unknown",
			label: "Status unknown",
			detail: `Unrecognised task status ${status}`,
			tone: "neutral"
		};
	}
	var TRACK = [
		"Submitted",
		"Queued",
		"Executing",
		"Review",
		"Done"
	];
	function trackIndex(step) {
		return {
			accepted: 0,
			queued: 1,
			running: 2,
			finished: 3,
			done: 4
		}[step] ?? null;
	}
	// \0desk:class-variance-authority.mjs
	var cva = DeskLibs.named["class-variance-authority"].cva;
	// \0desk:radix-ui.mjs
	var AlertDialog$1 = DeskLibs.named["radix-ui"].AlertDialog;
	var Collapsible$1 = DeskLibs.named["radix-ui"].Collapsible;
	var Dialog$1 = DeskLibs.named["radix-ui"].Dialog;
	DeskLibs.named["radix-ui"].Progress;
	DeskLibs.named["radix-ui"].ScrollArea;
	var Select$1 = DeskLibs.named["radix-ui"].Select;
	DeskLibs.named["radix-ui"].Separator;
	var Slot = DeskLibs.named["radix-ui"].Slot;
	var Tabs$1 = DeskLibs.named["radix-ui"].Tabs;
	var Tooltip$2 = DeskLibs.named["radix-ui"].Tooltip;
	// src/components/ui/button.tsx
	var import_jsx_runtime = __commonJSMin(((exports, module) => {
		module.exports = DeskLibs.jsxRuntime;
	}))();
	var buttonVariants = cva("group/button inline-flex shrink-0 items-center justify-center rounded-lg border border-transparent bg-clip-padding text-sm font-medium whitespace-nowrap transition-all outline-none select-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 active:not-aria-[haspopup]:translate-y-px disabled:pointer-events-none disabled:opacity-50 aria-invalid:border-destructive aria-invalid:ring-3 aria-invalid:ring-destructive/20 dark:aria-invalid:border-destructive/50 dark:aria-invalid:ring-destructive/40 [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4", {
		variants: {
			variant: {
				default: "bg-primary text-primary-foreground hover:bg-primary/80",
				outline: "border-border bg-background hover:bg-muted hover:text-foreground aria-expanded:bg-muted aria-expanded:text-foreground dark:border-input dark:bg-input/30 dark:hover:bg-input/50",
				secondary: "bg-secondary text-secondary-foreground hover:bg-[color-mix(in_oklch,var(--secondary),var(--foreground)_5%)] aria-expanded:bg-secondary aria-expanded:text-secondary-foreground",
				ghost: "hover:bg-muted hover:text-foreground aria-expanded:bg-muted aria-expanded:text-foreground dark:hover:bg-muted/50",
				destructive: "bg-destructive/10 text-destructive hover:bg-destructive/20 focus-visible:border-destructive/40 focus-visible:ring-destructive/20 dark:bg-destructive/20 dark:hover:bg-destructive/30 dark:focus-visible:ring-destructive/40",
				link: "text-primary underline-offset-4 hover:underline"
			},
			size: {
				default: "h-8 gap-1.5 px-2.5 has-data-[icon=inline-end]:pr-2 has-data-[icon=inline-start]:pl-2",
				xs: "h-6 gap-1 rounded-[min(var(--radius-md),10px)] px-2 text-xs in-data-[slot=button-group]:rounded-lg has-data-[icon=inline-end]:pr-1.5 has-data-[icon=inline-start]:pl-1.5 [&_svg:not([class*='size-'])]:size-3",
				sm: "h-7 gap-1 rounded-[min(var(--radius-md),12px)] px-2.5 text-[0.8rem] in-data-[slot=button-group]:rounded-lg has-data-[icon=inline-end]:pr-1.5 has-data-[icon=inline-start]:pl-1.5 [&_svg:not([class*='size-'])]:size-3.5",
				lg: "h-9 gap-1.5 px-2.5 has-data-[icon=inline-end]:pr-2 has-data-[icon=inline-start]:pl-2",
				icon: "size-8",
				"icon-xs": "size-6 rounded-[min(var(--radius-md),10px)] in-data-[slot=button-group]:rounded-lg [&_svg:not([class*='size-'])]:size-3",
				"icon-sm": "size-7 rounded-[min(var(--radius-md),12px)] in-data-[slot=button-group]:rounded-lg",
				"icon-lg": "size-9"
			}
		},
		defaultVariants: {
			variant: "default",
			size: "default"
		}
	});
	function Button({ className, variant = "default", size = "default", asChild = false, ...props }) {
		const Comp = asChild ? Slot.Root : "button";
		return (0, import_jsx_runtime.jsx)(Comp, {
			"data-slot": "button",
			"data-variant": variant,
			"data-size": size,
			className: cn(buttonVariants({
				variant,
				size,
				className
			})),
			...props
		});
	}
	// src/components/error-boundary.tsx
	var ErrorBoundary = class extends import__desk_react.Component {
		state = {
			error: null,
			key: this.props.resetKey
		};
		static getDerivedStateFromError(error) {
			return { error };
		}
		static getDerivedStateFromProps(props, state) {
			return props.resetKey === state.key ? null : {
				error: null,
				key: props.resetKey
			};
		}
		componentDidCatch(error, info) {
			console.error(`Founder Desk: ${this.props.label} failed to render`, error, info.componentStack);
		}
		render() {
			if (!this.state.error) return this.props.children;
			return (0, import_jsx_runtime.jsxs)("div", {
				role: "alert",
				className: "grid justify-items-start gap-2 py-6 text-sm",
				children: [
					(0, import_jsx_runtime.jsxs)("b", {
						className: "font-medium",
						children: [this.props.label, " could not be shown"]
					}),
					(0, import_jsx_runtime.jsxs)("span", {
						className: "text-muted-foreground [overflow-wrap:anywhere]",
						children: [this.state.error.message, ". Nothing was changed; no value is guessed."]
					}),
					(0, import_jsx_runtime.jsx)(Button, {
						size: "sm",
						variant: "outline",
						onClick: () => {
							this.props.onRetry?.();
							this.setState({ error: null });
						},
						children: "Try again"
					})
				]
			});
		}
	};
	// src/lib/return-focus.ts
	function useReturnFocus() {
		const last = (0, import__desk_react.useRef)(null);
		(0, import__desk_react.useEffect)(() => {
			const track = (e) => {
				const t = e.target;
				if (!t.closest?.("[role=dialog],[role=alertdialog]")) last.current = t;
			};
			document.addEventListener("focusin", track);
			return () => document.removeEventListener("focusin", track);
		}, []);
		return (e) => {
			if (last.current?.isConnected) {
				e.preventDefault();
				last.current.focus();
			}
		};
	}
	// \0desk:sonner.mjs
	var Toaster$1 = DeskLibs.named["sonner"].Toaster;
	var toast = DeskLibs.named["sonner"].toast;
	// src/lib/api.ts
	function metricSeries(m, days = 30) {
		return api(`/desk/metrics/series?${new URLSearchParams({
			source: m.source,
			subject: m.subject,
			metric: m.metric,
			window: m.window,
			days: String(days)
		})}`);
	}
	var ApiError = class extends Error {
		status;
		signIn;
		detail;
		constructor(status, detail, signIn = status === 401) {
			super(`${status} ${detail}`);
			this.status = status;
			this.signIn = signIn;
			this.detail = detail;
		}
	};
	var refusal = (e) => e instanceof ApiError ? e.detail : "Could not reach the API";
	function accessLogin(r) {
		if (!r.redirected || !r.url) return false;
		try {
			const u = new URL(r.url);
			const here = typeof location === "undefined" ? null : location.origin;
			const login = u.pathname === "/cdn-cgi/access/login" || u.pathname.startsWith("/cdn-cgi/access/login/");
			return u.protocol === "https:" && login && (u.hostname.endsWith(".cloudflareaccess.com") || u.origin === here);
		} catch {
			return false;
		}
	}
	async function api(path, body) {
		const response = await fetch(path, body === void 0 ? void 0 : {
			method: "POST",
			headers: { "content-type": "application/json" },
			body: JSON.stringify(body)
		});
		if (!response.ok) {
			let detail = response.statusText;
			try {
				detail = (await response.json()).detail || detail;
			} catch {}
			throw new ApiError(response.status, typeof detail === "string" ? detail : JSON.stringify(detail));
		}
		if (!response.headers.get("content-type")?.includes("application/json")) throw accessLogin(response) ? new ApiError(0, "Sign in again, then reload", true) : new ApiError(0, "Unexpected (non-JSON) API response; reload", false);
		try {
			return await response.json();
		} catch {
			throw new ApiError(0, "Invalid API response; reload to sign in", false);
		}
	}
	async function apiText(path) {
		const response = await fetch(path);
		if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
		return response.text();
	}
	// src/lib/refresh.ts
	function coalesce(fn) {
		let running = false, again = false;
		return async function run() {
			if (running) {
				again = true;
				return;
			}
			running = true;
			try {
				do {
					again = false;
					await fn();
				} while (again);
			} finally {
				running = false;
			}
		};
	}
	var SLOW_MS = 3e4;
	var FAST_MS = 3e3;
	var BURST_MS = 6e4;
	var due = (now, last, fastUntil) => now - last >= (now < fastUntil ? FAST_MS : SLOW_MS);
	// src/lib/changes.ts
	var FRESH_MS = 12e3;
	function statusChanges(prefix, prev, next, key, status, at) {
		if (!prev) return {};
		const before = new Map(prev.map((t) => [key(t), status(t)]));
		const out = {};
		for (const t of next) {
			const k = key(t), was = before.get(k), now = status(t);
			if (was !== now) out[`${prefix}:${k}`] = {
				from: was ?? null,
				to: now,
				at
			};
		}
		return out;
	}
	var prune = (c, now) => Object.fromEntries(Object.entries(c).filter(([, v]) => now - v.at < FRESH_MS));
	var describe = (k, c, humanize) => `${k.slice(k.indexOf(":") + 1)} ${c.from ? `moved from ${humanize(c.from)} to ${humanize(c.to)}` : `appeared: ${humanize(c.to)}`}`;
	var RETRY_REFUSED_MS = 6e4;
	var INITIAL = {
		open: false,
		everOpen: false,
		refused: false,
		degraded: false,
		heardAt: 0
	};
	function linkState(s, online, now) {
		if (!online) return "offline";
		if (s.refused) return "polling";
		if (!s.open) return s.everOpen ? "reconnecting" : "connecting";
		return s.degraded || now - s.heardAt > 45e3 ? "stale" : "live";
	}
	function connectLive({ url, onChange, onSnap, Source, now = Date.now, later = (fn, ms) => setTimeout(fn, ms), cancel = (t) => clearTimeout(t) }) {
		let snap = INITIAL, es = null, retry = null, stopped = false;
		const set = (patch) => {
			snap = {
				...snap,
				...patch
			};
			onSnap(snap);
		};
		const heard = (patch = {}) => set({
			heardAt: now(),
			degraded: false,
			...patch
		});
		const open = () => {
			if (stopped) return;
			es = new Source(url);
			es.onopen = () => heard({
				open: true,
				everOpen: true,
				refused: false
			});
			es.addEventListener("change", () => {
				heard();
				onChange();
			});
			es.addEventListener("heartbeat", () => heard());
			es.addEventListener("unavailable", () => set({ degraded: true }));
			es.onerror = () => {
				if (es?.readyState === 2) {
					es.close();
					set({
						open: false,
						refused: true
					});
					retry = later(open, RETRY_REFUSED_MS);
				} else set({ open: false });
			};
		};
		open();
		return () => {
			stopped = true;
			if (retry) cancel(retry);
			es?.close();
		};
	}
	// src/lib/draft.ts
	var signedOut = (e) => e instanceof ApiError && e.signIn;
	var draftAfterError = (e, draft) => signedOut(e) ? "" : draft;
	function draftAfterSend(current, sent) {
		if (current.startsWith(sent)) return current.slice(sent.length).replace(/^\s+/, "");
		return current.trim() === sent.trim() ? "" : current;
	}
	var homeAfterCreate = (home, seedText, sentText) => seedText ? draftAfterSend(home, sentText) : home;
	var handOff = (current, instruction) => current.trim() ? `${current.trimEnd()}\n${instruction}` : instruction;
	var NO_DIALOG = {
		composing: false,
		seed: {
			text: "",
			key: 0
		},
		sending: null
	};
	var openDialog = (d, text) => d.sending !== null ? d : {
		composing: true,
		seed: {
			text: text ?? "",
			key: d.seed.key + 1
		},
		sending: null
	};
	var closeDialog = (d) => d.sending !== null ? d : {
		...d,
		composing: false
	};
	var beginSend = (d) => d.composing && d.sending === null ? {
		...d,
		sending: d.seed.key
	} : null;
	var endSend = (d, key, ok) => d.sending !== key ? d : {
		...d,
		sending: null,
		composing: ok ? false : d.composing
	};
	var dialogAfterError = (e, d) => signedOut(e) ? {
		composing: false,
		seed: {
			text: "",
			key: d.seed.key + 1
		},
		sending: null
	} : d;
	// src/state.tsx
	var parse = () => {
		const [raw, key] = location.hash.replace(/^#\/?/, "").split("/");
		const page = resolvePage(raw);
		return page ? {
			page,
			key: key && decodeURIComponent(key)
		} : { page: "overview" };
	};
	var DeskContext = (0, import__desk_react.createContext)(null);
	var DraftContext = (0, import__desk_react.createContext)(null);
	var sessionLost = (e) => !(e instanceof ApiError) || [
		0,
		401,
		403
	].includes(e.status);
	function DeskProvider({ children }) {
		const [data, setData] = (0, import__desk_react.useState)(null);
		const [lastOk, setLastOk] = (0, import__desk_react.useState)(null);
		const [loading, setLoading] = (0, import__desk_react.useState)(false);
		const [error, setError] = (0, import__desk_react.useState)(null);
		const [online, setOnline] = (0, import__desk_react.useState)(navigator.onLine);
		const [route, setRoute] = (0, import__desk_react.useState)(parse);
		const [detail, open] = (0, import__desk_react.useState)(null);
		const [sent, setSent] = (0, import__desk_react.useState)([]);
		const [dialog, setDialog] = (0, import__desk_react.useState)(NO_DIALOG);
		const { composing, seed } = dialog;
		const sending = dialog.sending !== null;
		const dialogRef = (0, import__desk_react.useRef)(dialog);
		const applyDialog = (0, import__desk_react.useCallback)((fn) => {
			const next = fn(dialogRef.current);
			dialogRef.current = next;
			setDialog(next);
		}, []);
		const compose = (0, import__desk_react.useCallback)((o, text) => applyDialog((d) => o ? openDialog(d, text) : closeDialog(d)), [applyDialog]);
		const startSend = (0, import__desk_react.useCallback)(() => {
			const next = beginSend(dialogRef.current);
			if (!next) return null;
			applyDialog(() => next);
			return next.sending;
		}, [applyDialog]);
		const settleSend = (0, import__desk_react.useCallback)((key, ok) => applyDialog((d) => endSend(d, key, ok)), [applyDialog]);
		const [draft, setDraft] = (0, import__desk_react.useState)("");
		const pendingFocus = (0, import__desk_react.useRef)(false);
		const [focusTick, setFocusTick] = (0, import__desk_react.useState)(0);
		const focusDraft = (0, import__desk_react.useCallback)(() => {
			pendingFocus.current = true;
			setFocusTick((n) => n + 1);
		}, []);
		const takeFocus = (0, import__desk_react.useCallback)(() => {
			const p = pendingFocus.current;
			pendingFocus.current = false;
			return p;
		}, []);
		const requestId = (0, import__desk_react.useRef)(0);
		const hadData = (0, import__desk_react.useRef)(false);
		const [changes, setChanges] = (0, import__desk_react.useState)({});
		const prev = (0, import__desk_react.useRef)(null);
		const clearLiveData = (0, import__desk_react.useCallback)(() => {
			setData(null);
			setLastOk(null);
			open(null);
			setSent([]);
			prev.current = null;
			setChanges({});
			document.title = "Founder Desk";
		}, []);
		const endSession = (0, import__desk_react.useCallback)((e) => {
			clearLiveData();
			setDraft((cur) => draftAfterError(e, cur));
			applyDialog((d) => dialogAfterError(e, d));
		}, [clearLiveData, applyDialog]);
		const lastRead = (0, import__desk_react.useRef)(0);
		const fastUntil = (0, import__desk_react.useRef)(0);
		const read = (0, import__desk_react.useCallback)(async () => {
			if (!navigator.onLine) return;
			const id = ++requestId.current;
			lastRead.current = Date.now();
			setLoading(true);
			try {
				const state = await api("/desk/state");
				if (id !== requestId.current || !navigator.onLine) return;
				const at = Date.now();
				const p = prev.current;
				const fresh = p ? {
					...statusChanges("task", p.tasks, state.tasks, (t) => t.key, (t) => t.status, at),
					...statusChanges("agent", p.agents, state.agents, (a) => a.key, (a) => a.status, at),
					...statusChanges("event", p.activity, state.activity, (e) => String(e.id), () => "NEW", at)
				} : {};
				prev.current = state;
				if (Object.keys(fresh).length) {
					setChanges((c) => ({
						...prune(c, at),
						...fresh
					}));
					setTimeout(() => setChanges((c) => prune(c, Date.now())), FRESH_MS + 50);
				}
				setData(state);
				setLastOk(at);
				setError(null);
				hadData.current = true;
				const n = Array.isArray(state.needs_you) ? state.needs_you.length : 0;
				document.title = n ? `(${n}) Founder Desk` : "Founder Desk";
			} catch (e) {
				if (id !== requestId.current) return;
				const message = e.message;
				setError(message);
				if (sessionLost(e)) endSession(e);
				if (!hadData.current) toast.error(`Load failed: ${message}`);
			} finally {
				if (id === requestId.current) setLoading(false);
			}
		}, [endSession]);
		const reload = (0, import__desk_react.useMemo)(() => coalesce(read), [read]);
		const [link, setLink] = (0, import__desk_react.useState)(INITIAL);
		const streaming = (0, import__desk_react.useRef)(false);
		const kick = (0, import__desk_react.useCallback)(() => {
			fastUntil.current = Date.now() + BURST_MS;
			reload();
		}, [reload]);
		(0, import__desk_react.useEffect)(() => {
			reload();
			const stopLive = typeof EventSource === "undefined" ? () => {} : connectLive({
				url: "/desk/stream",
				Source: EventSource,
				onChange: () => {
					if (!document.hidden) reload();
				},
				onSnap: (s) => {
					streaming.current = s.open && !s.refused;
					setLink(s);
				}
			});
			const poll = setInterval(() => {
				if (!document.hidden && !streaming.current && due(Date.now(), lastRead.current, fastUntil.current)) reload();
			}, 1e3);
			const onVisible = () => {
				if (!document.hidden) reload();
			};
			const onOffline = () => {
				requestId.current++;
				setOnline(false);
				setLoading(false);
				clearLiveData();
				setError(null);
			};
			const onOnline = () => {
				setOnline(true);
				reload();
			};
			const onHash = () => {
				setRoute(parse());
				scrollTo(0, 0);
			};
			document.addEventListener("visibilitychange", onVisible);
			addEventListener("offline", onOffline);
			addEventListener("online", onOnline);
			addEventListener("hashchange", onHash);
			return () => {
				stopLive();
				clearInterval(poll);
				document.removeEventListener("visibilitychange", onVisible);
				removeEventListener("offline", onOffline);
				removeEventListener("online", onOnline);
				removeEventListener("hashchange", onHash);
			};
		}, [reload, clearLiveData]);
		const go = (0, import__desk_react.useCallback)((page, key) => {
			location.hash = `/${page}${key ? `/${encodeURIComponent(key)}` : ""}`;
		}, []);
		const act = (0, import__desk_react.useCallback)(async (path, body, done, refused) => {
			if (!navigator.onLine) {
				toast.error("Reconnect before making changes.");
				return false;
			}
			try {
				const result = await api(path, body);
				toast.success(typeof done === "function" ? done(result) : done);
				kick();
				return true;
			} catch (e) {
				if (sessionLost(e)) {
					endSession(e);
					reload();
				}
				if (refused && !sessionLost(e)) refused(refusal(e));
				else toast.error(e.message);
				return false;
			}
		}, [
			kick,
			reload,
			endSession
		]);
		const command = (0, import__desk_react.useCallback)(async (body, refused) => {
			if (!navigator.onLine) {
				toast.error("Reconnect before sending a command.");
				return null;
			}
			try {
				const out = await api("/desk/command", body);
				const c = {
					text: body.text,
					at: Date.now(),
					key: out.key,
					agent: out.agent
				};
				setSent((xs) => [c, ...xs.filter((x) => x.key !== c.key)].slice(0, 8));
				toast(`Command accepted · ${out.key} recorded as ${out.status} for ${out.agent}`, {
					description: "Not started yet. Its progress follows the task on Home and under ⌘K.",
					action: {
						label: "Open",
						onClick: () => open({
							kind: "task",
							key: out.key
						})
					}
				});
				kick();
				return c;
			} catch (e) {
				if (sessionLost(e)) {
					endSession(e);
					reload();
				}
				if (refused && !sessionLost(e)) refused(refusal(e));
				else toast.error(`Command not accepted: ${e.message}`);
				return null;
			}
		}, [
			kick,
			reload,
			endSession
		]);
		const value = (0, import__desk_react.useMemo)(() => ({
			data,
			link,
			lastOk,
			loading,
			error,
			online,
			reload,
			route,
			go,
			detail,
			open,
			act,
			command,
			sent,
			composing,
			compose,
			seed,
			sending,
			startSend,
			settleSend
		}), [
			data,
			link,
			lastOk,
			loading,
			error,
			online,
			reload,
			route,
			go,
			detail,
			act,
			command,
			sent,
			composing,
			compose,
			seed,
			sending,
			startSend,
			settleSend
		]);
		const draftValue = (0, import__desk_react.useMemo)(() => ({
			draft,
			setDraft,
			focusDraft,
			takeFocus,
			focusTick
		}), [
			draft,
			focusDraft,
			takeFocus,
			focusTick
		]);
		return (0, import_jsx_runtime.jsx)(DeskContext.Provider, {
			value,
			children: (0, import_jsx_runtime.jsx)(DraftContext.Provider, {
				value: draftValue,
				children: (0, import_jsx_runtime.jsxs)(ChangesContext.Provider, {
					value: changes,
					children: [(0, import_jsx_runtime.jsx)(ClockProvider, { children }), (0, import_jsx_runtime.jsx)(LiveAnnouncer, { changes })]
				})
			})
		});
	}
	var ChangesContext = (0, import__desk_react.createContext)({});
	var useChanges = () => (0, import__desk_react.useContext)(ChangesContext);
	var useChange = (kind, key) => useChanges()[`${kind}:${key}`];
	function LiveAnnouncer({ changes }) {
		const latest = Object.entries(changes).filter(([k]) => !k.startsWith("event:")).sort((a, b) => b[1].at - a[1].at).slice(0, 3);
		return (0, import_jsx_runtime.jsx)("div", {
			role: "status",
			"aria-live": "polite",
			className: "sr-only",
			children: latest.map(([k, c]) => describe(k, c, humanize)).join(". ")
		});
	}
	var SecondClock = (0, import__desk_react.createContext)(Date.now());
	var MinuteClock = (0, import__desk_react.createContext)(Date.now());
	function ClockProvider({ children }) {
		const [second, setSecond] = (0, import__desk_react.useState)(() => Date.now());
		const [minute, setMinute] = (0, import__desk_react.useState)(() => Date.now());
		(0, import__desk_react.useEffect)(() => {
			const tick = setInterval(() => {
				const t = Date.now();
				setSecond(t);
				setMinute((m) => Math.floor(t / 6e4) === Math.floor(m / 6e4) ? m : t);
			}, 1e3);
			return () => clearInterval(tick);
		}, []);
		return (0, import_jsx_runtime.jsx)(MinuteClock.Provider, {
			value: minute,
			children: (0, import_jsx_runtime.jsx)(SecondClock.Provider, {
				value: second,
				children
			})
		});
	}
	function useNow(resolution) {
		return (0, import__desk_react.useContext)(resolution === "second" ? SecondClock : MinuteClock);
	}
	function useLink() {
		const { link, online } = useDesk();
		return linkState(link, online, useNow("second"));
	}
	function useStale() {
		const { lastOk, error } = useDesk();
		const now = useNow("second");
		const live = useLink() === "live";
		return !!lastOk && (!!error || !live && now - lastOk > 9e4);
	}
	function useDraft() {
		const ctx = (0, import__desk_react.useContext)(DraftContext);
		if (!ctx) throw new Error("useDraft outside DeskProvider");
		return ctx;
	}
	function useDesk() {
		const ctx = (0, import__desk_react.useContext)(DeskContext);
		if (!ctx) throw new Error("useDesk outside DeskProvider");
		return ctx;
	}
	function useData() {
		const { data } = useDesk();
		if (!data) throw new Error("useData before first load");
		return data;
	}
	// src/components/desk.tsx
	var TEXT = {
		success: "text-success",
		info: "text-info",
		warning: "text-warning",
		danger: "text-destructive",
		neutral: "text-muted-foreground"
	};
	var DOT = {
		success: "bg-success",
		info: "bg-info",
		warning: "bg-warning",
		danger: "bg-destructive",
		neutral: "bg-muted-foreground/60"
	};
	var PILL = {
		success: "bg-success/10 text-success",
		info: "bg-info/10 text-info",
		warning: "bg-warning/12 text-warning",
		danger: "bg-destructive/10 text-destructive",
		neutral: "bg-muted text-muted-foreground"
	};
	function Status({ value, tone, label, pill, live, className }) {
		const t = tone ?? toneOf(value);
		return (0, import_jsx_runtime.jsxs)("span", {
			className: cn("inline-flex shrink-0 items-center gap-1.5 text-xs font-medium whitespace-nowrap", pill ? cn("h-5 rounded-full px-2", PILL[t]) : TEXT[t], className),
			children: [(0, import_jsx_runtime.jsx)("span", {
				className: cn("size-1.5 rounded-full", DOT[t], live && "desk-pulse"),
				"aria-hidden": true
			}), label ?? humanize(value ?? "UNKNOWN")]
		});
	}
	function Tag({ children, tone = "neutral", className }) {
		return (0, import_jsx_runtime.jsx)("span", {
			className: cn("inline-flex h-[18px] shrink-0 items-center whitespace-nowrap rounded-[4px] px-1.5 font-mono text-[11px] leading-none font-medium", PILL[tone], className),
			children
		});
	}
	var priorityTone = (p) => p === "P0" ? "danger" : p === "P1" ? "warning" : "neutral";
	function Section$1({ title, description, action, count, children, className, flush }) {
		return (0, import_jsx_runtime.jsxs)("section", {
			className: cn("grid min-w-0 content-start gap-3", className),
			children: [(0, import_jsx_runtime.jsxs)("header", {
				className: "flex min-h-8 items-end justify-between gap-3 border-b border-border/80 pb-2",
				children: [(0, import_jsx_runtime.jsxs)("div", {
					className: "min-w-0",
					children: [(0, import_jsx_runtime.jsxs)("h2", {
						className: "flex items-baseline gap-2 text-[15px] font-semibold tracking-tight",
						children: [title, count !== void 0 && (0, import_jsx_runtime.jsx)("span", {
							className: "num text-xs font-normal text-muted-foreground",
							children: count
						})]
					}), description && (0, import_jsx_runtime.jsx)("p", {
						className: "mt-0.5 text-xs text-muted-foreground",
						children: description
					})]
				}), action && (0, import_jsx_runtime.jsx)("div", {
					className: "flex max-w-[65%] min-w-0 flex-wrap items-center justify-end gap-x-2 text-right text-xs text-muted-foreground",
					children: action
				})]
			}), (0, import_jsx_runtime.jsx)("div", {
				className: cn(!flush && "min-w-0"),
				children
			})]
		});
	}
	function Calm({ title, children, status }) {
		return (0, import_jsx_runtime.jsxs)("div", {
			className: "grid gap-0.5 py-2.5 text-sm",
			children: [(0, import_jsx_runtime.jsxs)("div", {
				className: "flex items-center gap-2 font-medium",
				children: [status, title]
			}), children && (0, import_jsx_runtime.jsx)("p", {
				className: "text-[13px] text-muted-foreground",
				children
			})]
		});
	}
	function EmptyState({ icon, title, children, action }) {
		return (0, import_jsx_runtime.jsxs)("div", {
			className: "grid justify-items-center gap-2 rounded-xl border border-dashed px-6 py-12 text-center",
			children: [
				icon && (0, import_jsx_runtime.jsx)("div", {
					className: "mb-1 grid size-9 place-items-center rounded-lg bg-muted text-muted-foreground [&_svg]:size-4",
					children: icon
				}),
				(0, import_jsx_runtime.jsx)("p", {
					className: "text-sm font-medium",
					children: title
				}),
				children && (0, import_jsx_runtime.jsx)("p", {
					className: "max-w-sm text-[13px] text-muted-foreground",
					children
				}),
				action && (0, import_jsx_runtime.jsx)("div", {
					className: "mt-2",
					children: action
				})
			]
		});
	}
	function Facts({ items }) {
		return (0, import_jsx_runtime.jsx)("dl", {
			className: "grid grid-cols-[minmax(104px,max-content)_minmax(0,1fr)] gap-x-6 gap-y-2 text-[13px]",
			children: items.map(([k, v]) => (0, import_jsx_runtime.jsxs)("div", {
				className: "contents",
				children: [(0, import_jsx_runtime.jsx)("dt", {
					className: "text-muted-foreground",
					children: k
				}), (0, import_jsx_runtime.jsx)("dd", {
					className: "min-w-0 [overflow-wrap:anywhere]",
					children: v == null || v === "" ? (0, import_jsx_runtime.jsx)("span", {
						className: "text-muted-foreground",
						children: "No data yet"
					}) : v
				})]
			}, k))
		});
	}
	function PageHeader({ title, description, meta, children, eyebrow }) {
		return (0, import_jsx_runtime.jsxs)("header", {
			className: "page-heading flex flex-wrap items-end justify-between gap-x-8 gap-y-4",
			children: [(0, import_jsx_runtime.jsxs)("div", {
				className: "grid min-w-0 gap-1.5",
				children: [
					eyebrow && (0, import_jsx_runtime.jsx)("span", {
						className: "eyebrow",
						children: eyebrow
					}),
					(0, import_jsx_runtime.jsx)("h1", { children: title }),
					description && (0, import_jsx_runtime.jsx)("p", {
						className: "text-muted-foreground",
						children: description
					})
				]
			}), (meta || children) && (0, import_jsx_runtime.jsxs)("div", {
				className: "flex flex-wrap items-center gap-3 text-[13px] text-muted-foreground",
				children: [meta, children]
			})]
		});
	}
	function Summary({ parts }) {
		const shown = parts.filter(([n]) => n);
		if (!shown.length) return null;
		return (0, import_jsx_runtime.jsx)("span", {
			className: "num flex flex-wrap items-center gap-x-1.5",
			children: shown.map(([n, label, tone], i) => (0, import_jsx_runtime.jsxs)("span", {
				className: "flex items-center gap-1.5",
				children: [
					i > 0 && (0, import_jsx_runtime.jsx)("span", {
						className: "text-border",
						children: "·"
					}),
					(0, import_jsx_runtime.jsx)("b", {
						className: cn("font-medium text-foreground", tone && TEXT[tone]),
						children: n
					}),
					label
				]
			}, label))
		});
	}
	function FigureStrip({ items, label = "Key figures" }) {
		const cols = items.length === 3 ? "lg:grid-cols-3" : items.length === 2 ? "lg:grid-cols-2" : "lg:grid-cols-4";
		return (0, import_jsx_runtime.jsx)("section", {
			"aria-label": label,
			className: cn("grid grid-cols-2 gap-px overflow-hidden rounded-xl border bg-border", cols),
			children: items.map((c) => {
				const cls = cn("grid min-w-0 content-start gap-1 bg-card px-4 py-3.5 text-left sm:px-5 sm:py-4", items.length === 3 && "max-lg:last:col-span-2");
				const body = (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
					(0, import_jsx_runtime.jsx)("span", {
						className: "eyebrow",
						children: c.label
					}),
					(0, import_jsx_runtime.jsx)("span", {
						className: cn("metric", c.tone === "danger" && "text-destructive", c.tone === "warning" && "text-warning"),
						children: c.value
					}),
					c.sub && (0, import_jsx_runtime.jsx)("span", {
						className: "text-xs leading-snug text-pretty text-muted-foreground",
						children: c.sub
					})
				] });
				return c.onClick ? (0, import_jsx_runtime.jsx)("button", {
					type: "button",
					onClick: c.onClick,
					className: cn(cls, "transition-colors duration-150 hover:bg-muted/50 focus-visible:bg-muted/50 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring"),
					children: body
				}, c.label) : (0, import_jsx_runtime.jsx)("div", {
					className: cls,
					children: body
				}, c.label);
			})
		});
	}
	function ClampText({ children, className }) {
		const ref = (0, import__desk_react.useRef)(null);
		const [open, setOpen] = (0, import__desk_react.useState)(false);
		const [cut, setCut] = (0, import__desk_react.useState)(false);
		(0, import__desk_react.useLayoutEffect)(() => {
			const e = ref.current;
			if (e && !open) setCut(e.scrollHeight > e.clientHeight + 1);
		}, [children, open]);
		return (0, import_jsx_runtime.jsxs)("span", {
			className: "grid justify-items-start gap-1",
			children: [(0, import_jsx_runtime.jsx)("span", {
				ref,
				className: cn("[overflow-wrap:anywhere]", !open && "line-clamp-4", className),
				children
			}), (cut || open) && (0, import_jsx_runtime.jsx)("button", {
				type: "button",
				"aria-expanded": open,
				onClick: () => setOpen((o) => !o),
				className: "rounded-sm text-xs font-medium text-muted-foreground underline-offset-2 hover:text-foreground hover:underline focus-visible:ring-2 focus-visible:ring-ring/60 focus-visible:outline-none",
				children: open ? "Show less" : "Show more"
			})]
		});
	}
	function Disclosure({ title, hint, children }) {
		return (0, import_jsx_runtime.jsxs)("details", {
			className: "group grid min-w-0 grid-cols-1 rounded-xl border bg-card open:gap-6 open:pb-5",
			children: [(0, import_jsx_runtime.jsxs)("summary", {
				className: "flex min-h-12 min-w-0 cursor-pointer list-none items-center gap-2 rounded-xl px-4 text-[13px] transition-colors hover:bg-muted/40 focus-visible:outline-2 focus-visible:outline-ring [&::-webkit-details-marker]:hidden",
				children: [
					(0, import_jsx_runtime.jsx)(ChevronRight, {
						"aria-hidden": true,
						className: "size-4 text-muted-foreground transition-transform duration-150 group-open:rotate-90"
					}),
					(0, import_jsx_runtime.jsx)("span", {
						className: "shrink-0 font-semibold",
						children: title
					}),
					hint && (0, import_jsx_runtime.jsx)("span", {
						className: "min-w-0 truncate text-xs text-muted-foreground",
						children: hint
					})
				]
			}), (0, import_jsx_runtime.jsx)("div", {
				className: "grid min-w-0 gap-10 px-4 sm:px-5",
				children
			})]
		});
	}
	function Expandable({ summary, children }) {
		return (0, import_jsx_runtime.jsxs)("details", {
			className: "group min-w-0",
			children: [(0, import_jsx_runtime.jsxs)("summary", {
				className: "flex min-h-11 min-w-0 cursor-pointer list-none items-center gap-3 py-2.5 text-sm transition-colors hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring [&::-webkit-details-marker]:hidden",
				children: [(0, import_jsx_runtime.jsx)(ChevronRight, {
					"aria-hidden": true,
					className: "size-4 shrink-0 text-muted-foreground transition-transform duration-150 group-open:rotate-90"
				}), (0, import_jsx_runtime.jsx)("span", {
					className: "flex min-w-0 flex-1 items-center gap-3",
					children: summary
				})]
			}), (0, import_jsx_runtime.jsx)("div", {
				className: "grid min-w-0 gap-2 pb-4 pl-7 [overflow-wrap:anywhere]",
				children
			})]
		});
	}
	var TaskKey = ({ k, className }) => (0, import_jsx_runtime.jsx)("span", {
		className: cn("font-mono text-xs text-muted-foreground", className),
		children: k
	});
	var Muted = ({ children, className }) => (0, import_jsx_runtime.jsx)("span", {
		className: cn("text-muted-foreground", className),
		children
	});
	function ListRow({ onClick, children, className }) {
		return (0, import_jsx_runtime.jsx)("button", {
			type: "button",
			onClick,
			className: cn("group/row -mx-2 flex w-[calc(100%+1rem)] items-center gap-3 rounded-md px-2 py-2 text-left text-sm transition-colors duration-150 hover:bg-muted/60 focus-visible:bg-muted/60 focus-visible:ring-2 focus-visible:ring-ring/60 focus-visible:outline-none", className),
			children
		});
	}
	function CommandTrack({ l, compact }) {
		const at = trackIndex(l.step);
		if (at === null) return (0, import_jsx_runtime.jsx)(Status, {
			value: l.step,
			label: l.label,
			tone: l.tone
		});
		return (0, import_jsx_runtime.jsxs)("span", {
			className: "inline-flex items-center gap-2",
			title: l.detail,
			"aria-label": `${l.label}: ${l.detail}`,
			children: [(0, import_jsx_runtime.jsx)("span", {
				className: "flex items-center gap-[3px]",
				"aria-hidden": true,
				children: TRACK.map((s, i) => (0, import_jsx_runtime.jsx)("i", { className: cn("h-1 rounded-full transition-colors duration-200", compact ? "w-2.5" : "w-4", i < at ? "bg-foreground/45" : i === at ? l.step === "running" ? "desk-pulse bg-info" : l.step === "finished" ? "bg-warning" : "bg-foreground" : "bg-border") }, s))
			}), (0, import_jsx_runtime.jsx)("span", {
				className: cn("text-xs font-medium whitespace-nowrap", TEXT[l.tone] === "text-muted-foreground" ? "text-foreground" : TEXT[l.tone]),
				children: l.label
			})]
		});
	}
	function Panel({ title, action, children, className, description, count }) {
		return (0, import_jsx_runtime.jsxs)("section", {
			className: cn("grid min-w-0 content-start gap-2.5", className),
			children: [title && (0, import_jsx_runtime.jsxs)("header", {
				className: "flex min-h-7 items-end justify-between gap-3 px-0.5",
				children: [(0, import_jsx_runtime.jsxs)("div", {
					className: "min-w-0",
					children: [(0, import_jsx_runtime.jsxs)("h2", {
						className: "flex items-baseline gap-2 text-[13px] leading-6 font-semibold tracking-[-0.005em]",
						children: [title, count !== void 0 && (0, import_jsx_runtime.jsx)("span", {
							className: "num rounded-full bg-muted px-1.5 text-[11px] leading-[18px] font-medium text-muted-foreground",
							children: count
						})]
					}), description && (0, import_jsx_runtime.jsx)("p", {
						className: "text-xs text-muted-foreground",
						children: description
					})]
				}), action && (0, import_jsx_runtime.jsx)("div", {
					className: "flex max-w-[65%] min-w-0 flex-wrap items-center justify-end gap-x-3 text-xs text-muted-foreground",
					children: action
				})]
			}), (0, import_jsx_runtime.jsx)("div", {
				className: "panel min-w-0 divide-y divide-border/70",
				children
			})]
		});
	}
	function PanelRow({ onClick, lead, title, meta, trail, tone, className, label }) {
		const body = (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
			lead && (0, import_jsx_runtime.jsx)("span", {
				className: "mt-[3px] flex w-4 shrink-0 justify-center self-start",
				children: lead
			}),
			(0, import_jsx_runtime.jsxs)("span", {
				className: "grid min-w-0 flex-1 gap-0.5",
				children: [(0, import_jsx_runtime.jsx)("span", {
					className: "line-clamp-2 text-[14px] leading-5 font-medium [overflow-wrap:anywhere] sm:truncate sm:[display:block]",
					children: title
				}), meta && (0, import_jsx_runtime.jsx)("span", {
					className: cn("line-clamp-2 text-[13px] leading-5 text-muted-foreground [overflow-wrap:anywhere]", tone && tone !== "neutral" && TEXT[tone]),
					children: meta
				})]
			}),
			trail && (0, import_jsx_runtime.jsx)("span", {
				className: "flex shrink-0 items-center gap-2 self-center text-xs text-muted-foreground max-sm:order-last max-sm:w-full max-sm:pl-7",
				children: trail
			})
		] });
		const cls = cn("flex w-full items-start gap-x-3 gap-y-1.5 px-4 py-3 text-left first:rounded-t-[inherit] last:rounded-b-[inherit] max-sm:flex-wrap", className);
		return onClick ? (0, import_jsx_runtime.jsx)("button", {
			type: "button",
			"aria-label": label,
			onClick,
			className: cn(cls, "transition-colors duration-150 hover:bg-muted/50 focus-visible:bg-muted/50 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring"),
			children: body
		}) : (0, import_jsx_runtime.jsx)("div", {
			className: cls,
			children: body
		});
	}
	function PanelEmpty({ title, children, action }) {
		return (0, import_jsx_runtime.jsxs)("div", {
			className: "grid gap-1 px-4 py-5 text-sm",
			children: [
				(0, import_jsx_runtime.jsx)("span", {
					className: "font-medium",
					children: title
				}),
				children && (0, import_jsx_runtime.jsx)("span", {
					className: "text-[13px] text-muted-foreground",
					children
				}),
				action && (0, import_jsx_runtime.jsx)("span", {
					className: "mt-1.5",
					children: action
				})
			]
		});
	}
	var Dot = ({ tone, live, className }) => (0, import_jsx_runtime.jsx)("span", {
		"aria-hidden": true,
		className: cn("inline-block size-2 shrink-0 rounded-full", DOT[tone], live && "desk-pulse", className)
	});
	function ChangeMark({ c, className }) {
		if (!c) return null;
		return (0, import_jsx_runtime.jsxs)("span", {
			className: cn("inline-flex shrink-0 items-center gap-1 rounded-full bg-info/10 px-1.5 py-px text-[11px] font-medium text-info", className),
			children: [(0, import_jsx_runtime.jsx)("span", {
				"aria-hidden": true,
				className: "size-1 rounded-full bg-current"
			}), c.from ? `was ${humanize(c.from)}` : "new"]
		});
	}
	// src/lib/ready.ts
	var FROM = [
		"BACKLOG",
		"IDEA",
		"BLOCKED",
		"FAILED",
		"WAITING_EXTERNAL"
	];
	var stoppedWithPr = (t) => t.status === "BLOCKED" && [
		"PR_OPEN",
		"CI",
		"READY_TO_MERGE"
	].includes(improvementStage(t.context) ?? "");
	var improvementStage = (context) => {
		const stage = context?.improvement?.stage;
		return typeof stage === "string" ? stage : null;
	};
	var prEnded = (t) => t.status !== "BLOCKED" ? null : t.error?.startsWith("PR closed without merge") ? "closed" : t.error?.startsWith("Merge not recorded: ") ? "merged" : null;
	function canOfferReady(t) {
		return FROM.includes(t.status) && !stoppedWithPr(t) && prEnded(t) === null && !t.runs.some((r) => r.status === "STARTED");
	}
	function readyNote(t) {
		const ctx = t.context ?? {};
		if (typeof t.retry_count === "number" && typeof t.max_attempts === "number" && t.retry_count >= t.max_attempts) return `All ${t.max_attempts} attempts are used; the worker will not retry it on its own.`;
		if (ctx.autonomous !== true) return "Not opted in to unattended work: READY makes it available to an attended run, not the worker.";
		return null;
	}
	var isCodeWrite = (t) => t.context?.write === true;
	// src/lib/task-story.ts
	var GROUPS = [
		{
			key: "attention",
			label: "Needs attention",
			tone: "danger",
			statuses: [
				"WAITING_APPROVAL",
				"BLOCKED",
				"FAILED"
			]
		},
		{
			key: "running",
			label: "Running",
			tone: "info",
			statuses: ["IN_PROGRESS"]
		},
		{
			key: "review",
			label: "In review",
			tone: "warning",
			statuses: ["REVIEW"]
		},
		{
			key: "next",
			label: "Up next",
			tone: "neutral",
			statuses: ["READY", "QUEUED"]
		},
		{
			key: "waiting",
			label: "Waiting outside",
			tone: "warning",
			statuses: ["WAITING_EXTERNAL"]
		},
		{
			key: "backlog",
			label: "Backlog",
			tone: "neutral",
			statuses: ["IDEA", "BACKLOG"]
		},
		{
			key: "closed",
			label: "Closed",
			tone: "neutral",
			statuses: ["DONE", "CANCELLED"]
		}
	];
	function groupOf(status) {
		return GROUPS.find((g) => g.statuses.includes(status))?.key ?? "attention";
	}
	var isActive = (status) => !["closed", "backlog"].includes(groupOf(status));
	function nextLine(t, opts = {}) {
		const who = t.agent ?? null;
		switch (t.status) {
			case "WAITING_APPROVAL": return "Waiting for your approval";
			case "BLOCKED": return opts.reason ? `Blocked: ${opts.reason}` : "Blocked. The reason is recorded on the task";
			case "FAILED": return opts.reason ? `Failed: ${opts.reason}` : "Failed. The error is recorded on the task";
			case "IN_PROGRESS": return `${who ? cap(who) : "An agent"} is working on it`;
			case "REVIEW": return "Agent finished. Not done until the result is reviewed";
			case "READY":
			case "QUEUED":
				if (opts.paused) return "Queued, but agent execution is paused";
				return who ? `Queued for ${who}; not started yet` : "Queued with no agent assigned";
			case "WAITING_EXTERNAL": return "Waiting for evidence from outside the company";
			case "IDEA":
			case "BACKLOG": return "Not scheduled";
			case "DONE": return "Closed as done";
			case "CANCELLED": return "Cancelled";
			default: return `Unrecognised status ${t.status}`;
		}
	}
	var cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
	var CODE_REVIEW = {
		PR_OPEN: ["The pull request is open", "CI runs on it. If GitHub asks for it, approve the workflow run on the pull request."],
		CI: ["CI is judging the pull request", "Green CI makes it ready to merge; a failure is repaired at most twice, each time under a Stage C authorization. If GitHub asks for it, approve the workflow run on the pull request."],
		READY_TO_MERGE: ["CI passed. Not merged yet", "The Merge panel below says what it waits for: the merge host, your authorization, or an earlier merge call."],
		MERGED: ["Merged. Not in production yet", "It is verified after a release that contains the merge is live and CI on main passed."],
		VERIFYING: ["Live in production; the verification is being recorded", "Nothing to do."],
		MEASURED: ["Finished: merged, live and verified", "Nothing further."],
		ABANDONED: ["Ended; no merge is recorded here", "Do not reopen its pull request: a merge call made before may still complete, and Needs you then shows it. The same request can be made again as a new task."]
	};
	function story(t, opts = {}) {
		const waitingOn = t.dependencies.filter((d) => d.status !== "DONE");
		const lastRun = t.runs[0];
		const recorded = t.error?.trim() || (t.supervisor && t.supervisor.verdict !== "APPROVED" ? t.supervisor.notes?.trim() : null) || lastRun?.error?.trim() || null;
		const stopped = ["BLOCKED", "FAILED"].includes(t.status);
		const blocker = stopped ? recorded ?? "unrecorded" : t.status === "WAITING_APPROVAL" || t.approval_required && ["READY", "QUEUED"].includes(t.status) ? "Founder approval is required before it can continue" : t.status === "WAITING_EXTERNAL" ? "Waiting for evidence from outside the company" : waitingOn.length && isActive(t.status) && t.status !== "IN_PROGRESS" ? `Waiting for ${waitingOn.map((d) => d.key).join(", ")}` : null;
		const tone = stopped ? "danger" : [
			"WAITING_APPROVAL",
			"WAITING_EXTERNAL",
			"REVIEW"
		].includes(t.status) ? "warning" : t.status === "IN_PROGRESS" ? "info" : "neutral";
		const review = t.status === "REVIEW" ? CODE_REVIEW[improvementStage(t.context) ?? ""] : void 0;
		const again = isCodeWrite(t) && t.status === "READY" && lastRun !== void 0;
		const now = review ? review[0] : t.status === "BLOCKED" ? "Stopped. It will not continue on its own" : t.status === "FAILED" ? "Failed. It will not retry on its own" : nextLine({
			status: t.status,
			agent: t.assigned_agent
		}, { paused: opts.paused });
		const next = review ? review[1] : prEnded(t) === "closed" ? "Its pull request is closed, so this task is over. The same request can be made again as a new task." : prEnded(t) === "merged" ? "Review that merge on GitHub and revert it there if it is unwanted. This task runs no more code." : stoppedWithPr(t) ? "It cannot continue. Close its pull request on GitHub; a few minutes later, while agents are running, the same request can be made again as a new task." : again && !opts.paused ? `The last attempt ended${lastRun.error?.trim() ? `: ${lastRun.error.trim()}` : ""}. The next one needs a new Stage C authorization, unless a standing one covers it.` : {
			WAITING_APPROVAL: "It continues after the approval is granted in Approvals.",
			BLOCKED: "It stays blocked until the cause is fixed, then it can be re-queued.",
			FAILED: "It will not retry on its own. Reassign it or create a follow-up task.",
			IN_PROGRESS: "The agent records a result; the supervisor then reviews it.",
			REVIEW: "A reviewer accepts or rejects the result. Only then can it be closed as done.",
			READY: opts.paused ? "It starts once agent execution is resumed." : "The worker picks it up on a coming tick.",
			QUEUED: opts.paused ? "It starts once agent execution is resumed." : "The worker picks it up on a coming tick.",
			WAITING_EXTERNAL: "It returns to the queue when the outside evidence arrives.",
			DONE: "Nothing further. The result and evidence are below.",
			CANCELLED: "Nothing further."
		}[t.status] ?? "Not scheduled.";
		const founder = [];
		if (t.approval_required && isActive(t.status)) founder.push("approve");
		if (isActive(t.status)) founder.push("assign");
		if ([
			"FAILED",
			"BLOCKED",
			"CANCELLED",
			"DONE"
		].includes(t.status)) founder.push("follow-up");
		return {
			now,
			tone,
			blocker,
			waitingOn,
			next,
			founder
		};
	}
	function attentionBreakdown(tasks) {
		const n = (s) => tasks.filter((t) => t.status === s).length;
		const parts = [
			["FAILED", "failed"],
			["BLOCKED", "blocked"],
			["WAITING_APPROVAL", "awaiting approval"]
		].filter(([s]) => n(s)).map(([s, label]) => `${n(s)} ${label}`);
		return parts.length ? parts.join(" · ") : null;
	}
	function oldestUpdate(tasks, status) {
		return tasks.filter((t) => t.status === status).map((t) => t.updated_at).sort()[0] ?? null;
	}
	// src/components/ui/collapsible.tsx
	function Collapsible({ ...props }) {
		return (0, import_jsx_runtime.jsx)(Collapsible$1.Root, {
			"data-slot": "collapsible",
			...props
		});
	}
	function CollapsibleTrigger({ ...props }) {
		return (0, import_jsx_runtime.jsx)(Collapsible$1.CollapsibleTrigger, {
			"data-slot": "collapsible-trigger",
			...props
		});
	}
	function CollapsibleContent({ ...props }) {
		return (0, import_jsx_runtime.jsx)(Collapsible$1.CollapsibleContent, {
			"data-slot": "collapsible-content",
			...props
		});
	}
	// src/components/ui/select.tsx
	function Select({ ...props }) {
		return (0, import_jsx_runtime.jsx)(Select$1.Root, {
			"data-slot": "select",
			...props
		});
	}
	function SelectValue({ ...props }) {
		return (0, import_jsx_runtime.jsx)(Select$1.Value, {
			"data-slot": "select-value",
			...props
		});
	}
	function SelectTrigger({ className, size = "default", children, ...props }) {
		return (0, import_jsx_runtime.jsxs)(Select$1.Trigger, {
			"data-slot": "select-trigger",
			"data-size": size,
			className: cn("flex w-fit items-center justify-between gap-1.5 rounded-lg border border-input bg-transparent py-2 pr-2 pl-2.5 text-sm whitespace-nowrap transition-colors outline-none select-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-50 aria-invalid:border-destructive aria-invalid:ring-3 aria-invalid:ring-destructive/20 data-placeholder:text-muted-foreground data-[size=default]:h-8 data-[size=sm]:h-7 data-[size=sm]:rounded-[min(var(--radius-md),10px)] *:data-[slot=select-value]:line-clamp-1 *:data-[slot=select-value]:flex *:data-[slot=select-value]:items-center *:data-[slot=select-value]:gap-1.5 dark:bg-input/30 dark:hover:bg-input/50 dark:aria-invalid:border-destructive/50 dark:aria-invalid:ring-destructive/40 [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4", className),
			...props,
			children: [children, (0, import_jsx_runtime.jsx)(Select$1.Icon, {
				asChild: true,
				children: (0, import_jsx_runtime.jsx)(ChevronDown, { className: "pointer-events-none size-4 text-muted-foreground" })
			})]
		});
	}
	function SelectContent({ className, children, position = "item-aligned", align = "center", ...props }) {
		return (0, import_jsx_runtime.jsx)(Select$1.Portal, { children: (0, import_jsx_runtime.jsxs)(Select$1.Content, {
			"data-slot": "select-content",
			"data-align-trigger": position === "item-aligned",
			className: cn("relative z-50 max-h-(--radix-select-content-available-height) min-w-36 origin-(--radix-select-content-transform-origin) overflow-x-hidden overflow-y-auto rounded-lg bg-popover text-popover-foreground shadow-md ring-1 ring-foreground/10 duration-100 data-[align-trigger=true]:animate-none data-[side=bottom]:slide-in-from-top-2 data-[side=left]:slide-in-from-right-2 data-[side=right]:slide-in-from-left-2 data-[side=top]:slide-in-from-bottom-2 data-open:animate-in data-open:fade-in-0 data-open:zoom-in-95 data-closed:animate-out data-closed:fade-out-0 data-closed:zoom-out-95", position === "popper" && "data-[side=bottom]:translate-y-1 data-[side=left]:-translate-x-1 data-[side=right]:translate-x-1 data-[side=top]:-translate-y-1", className),
			position,
			align,
			...props,
			children: [
				(0, import_jsx_runtime.jsx)(SelectScrollUpButton, {}),
				(0, import_jsx_runtime.jsx)(Select$1.Viewport, {
					"data-position": position,
					className: cn("data-[position=popper]:h-(--radix-select-trigger-height) data-[position=popper]:w-full data-[position=popper]:min-w-(--radix-select-trigger-width)", position === "popper" && ""),
					children
				}),
				(0, import_jsx_runtime.jsx)(SelectScrollDownButton, {})
			]
		}) });
	}
	function SelectItem({ className, children, ...props }) {
		return (0, import_jsx_runtime.jsxs)(Select$1.Item, {
			"data-slot": "select-item",
			className: cn("relative flex w-full cursor-default items-center gap-1.5 rounded-md py-1 pr-8 pl-1.5 text-sm outline-hidden select-none focus:bg-accent focus:text-accent-foreground not-data-[variant=destructive]:focus:**:text-accent-foreground data-disabled:pointer-events-none data-disabled:opacity-50 [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4 *:[span]:last:flex *:[span]:last:items-center *:[span]:last:gap-2", className),
			...props,
			children: [(0, import_jsx_runtime.jsx)("span", {
				className: "pointer-events-none absolute right-2 flex size-4 items-center justify-center",
				children: (0, import_jsx_runtime.jsx)(Select$1.ItemIndicator, { children: (0, import_jsx_runtime.jsx)(Check, { className: "pointer-events-none" }) })
			}), (0, import_jsx_runtime.jsx)(Select$1.ItemText, { children })]
		});
	}
	function SelectScrollUpButton({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)(Select$1.ScrollUpButton, {
			"data-slot": "select-scroll-up-button",
			className: cn("z-10 flex cursor-default items-center justify-center bg-popover py-1 [&_svg:not([class*='size-'])]:size-4", className),
			...props,
			children: (0, import_jsx_runtime.jsx)(ChevronUp, {})
		});
	}
	function SelectScrollDownButton({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)(Select$1.ScrollDownButton, {
			"data-slot": "select-scroll-down-button",
			className: cn("z-10 flex cursor-default items-center justify-center bg-popover py-1 [&_svg:not([class*='size-'])]:size-4", className),
			...props,
			children: (0, import_jsx_runtime.jsx)(ChevronDown, {})
		});
	}
	// src/components/ui/sheet.tsx
	function Sheet({ ...props }) {
		return (0, import_jsx_runtime.jsx)(Dialog$1.Root, {
			"data-slot": "sheet",
			...props
		});
	}
	function SheetPortal({ ...props }) {
		return (0, import_jsx_runtime.jsx)(Dialog$1.Portal, {
			"data-slot": "sheet-portal",
			...props
		});
	}
	function SheetOverlay({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)(Dialog$1.Overlay, {
			"data-slot": "sheet-overlay",
			className: cn("fixed inset-0 z-50 bg-black/20 duration-150 dark:bg-black/50 supports-backdrop-filter:backdrop-blur-xs data-open:animate-in data-open:fade-in-0 data-closed:animate-out data-closed:fade-out-0", className),
			...props
		});
	}
	function SheetContent({ className, children, side = "right", showCloseButton = true, ...props }) {
		return (0, import_jsx_runtime.jsxs)(SheetPortal, { children: [(0, import_jsx_runtime.jsx)(SheetOverlay, {}), (0, import_jsx_runtime.jsxs)(Dialog$1.Content, {
			"data-slot": "sheet-content",
			"data-side": side,
			className: cn("fixed z-50 flex flex-col gap-4 bg-popover bg-clip-padding text-sm text-popover-foreground shadow-float transition duration-200 ease-out-quint data-[side=bottom]:inset-x-0 data-[side=bottom]:bottom-0 data-[side=bottom]:h-auto data-[side=bottom]:border-t data-[side=left]:inset-y-0 data-[side=left]:left-0 data-[side=left]:h-full data-[side=left]:w-3/4 data-[side=left]:border-r data-[side=right]:inset-y-0 data-[side=right]:right-0 data-[side=right]:h-full data-[side=right]:w-3/4 data-[side=right]:border-l data-[side=top]:inset-x-0 data-[side=top]:top-0 data-[side=top]:h-auto data-[side=top]:border-b data-[side=left]:sm:max-w-sm data-[side=right]:sm:max-w-sm data-open:animate-in data-open:fade-in-0 data-[side=bottom]:data-open:slide-in-from-bottom-10 data-[side=left]:data-open:slide-in-from-left-10 data-[side=right]:data-open:slide-in-from-right-10 data-[side=top]:data-open:slide-in-from-top-10 data-closed:animate-out data-closed:fade-out-0 data-[side=bottom]:data-closed:slide-out-to-bottom-10 data-[side=left]:data-closed:slide-out-to-left-10 data-[side=right]:data-closed:slide-out-to-right-10 data-[side=top]:data-closed:slide-out-to-top-10", className),
			...props,
			children: [children, showCloseButton && (0, import_jsx_runtime.jsx)(Dialog$1.Close, {
				"data-slot": "sheet-close",
				asChild: true,
				children: (0, import_jsx_runtime.jsxs)(Button, {
					variant: "ghost",
					className: "absolute top-3 right-3 z-20",
					size: "icon-sm",
					children: [(0, import_jsx_runtime.jsx)(X, {}), (0, import_jsx_runtime.jsx)("span", {
						className: "sr-only",
						children: "Close"
					})]
				})
			})]
		})] });
	}
	function SheetHeader({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)("div", {
			"data-slot": "sheet-header",
			className: cn("flex flex-col gap-0.5 p-4", className),
			...props
		});
	}
	function SheetTitle({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)(Dialog$1.Title, {
			"data-slot": "sheet-title",
			className: cn("font-heading text-base font-medium text-foreground", className),
			...props
		});
	}
	function SheetDescription({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)(Dialog$1.Description, {
			"data-slot": "sheet-description",
			className: cn("text-sm text-muted-foreground", className),
			...props
		});
	}
	// src/components/ui/skeleton.tsx
	function Skeleton({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)("div", {
			"data-slot": "skeleton",
			className: cn("animate-pulse rounded-md bg-foreground/[0.07]", className),
			...props
		});
	}
	// src/components/ui/alert-dialog.tsx
	function AlertDialog({ ...props }) {
		return (0, import_jsx_runtime.jsx)(AlertDialog$1.Root, {
			"data-slot": "alert-dialog",
			...props
		});
	}
	function AlertDialogTrigger({ ...props }) {
		return (0, import_jsx_runtime.jsx)(AlertDialog$1.Trigger, {
			"data-slot": "alert-dialog-trigger",
			...props
		});
	}
	function AlertDialogPortal({ ...props }) {
		return (0, import_jsx_runtime.jsx)(AlertDialog$1.Portal, {
			"data-slot": "alert-dialog-portal",
			...props
		});
	}
	function AlertDialogOverlay({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)(AlertDialog$1.Overlay, {
			"data-slot": "alert-dialog-overlay",
			className: cn("fixed inset-0 z-50 bg-black/20 duration-150 dark:bg-black/50 supports-backdrop-filter:backdrop-blur-xs data-open:animate-in data-open:fade-in-0 data-closed:animate-out data-closed:fade-out-0", className),
			...props
		});
	}
	function AlertDialogContent({ className, size = "default", ...props }) {
		return (0, import_jsx_runtime.jsxs)(AlertDialogPortal, { children: [(0, import_jsx_runtime.jsx)(AlertDialogOverlay, {}), (0, import_jsx_runtime.jsx)(AlertDialog$1.Content, {
			"data-slot": "alert-dialog-content",
			"data-size": size,
			className: cn("group/alert-dialog-content fixed top-1/2 left-1/2 z-50 grid w-full -translate-x-1/2 -translate-y-1/2 gap-4 rounded-xl bg-popover p-5 text-popover-foreground shadow-float ring-1 ring-foreground/10 duration-150 outline-none data-[size=default]:max-w-xs data-[size=sm]:max-w-xs data-[size=default]:sm:max-w-sm data-open:animate-in data-open:fade-in-0 data-open:zoom-in-95 data-closed:animate-out data-closed:fade-out-0 data-closed:zoom-out-95", className),
			...props
		})] });
	}
	function AlertDialogHeader({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)("div", {
			"data-slot": "alert-dialog-header",
			className: cn("grid grid-rows-[auto_1fr] place-items-center gap-1.5 text-center has-data-[slot=alert-dialog-media]:grid-rows-[auto_auto_1fr] has-data-[slot=alert-dialog-media]:gap-x-4 sm:group-data-[size=default]/alert-dialog-content:place-items-start sm:group-data-[size=default]/alert-dialog-content:text-left sm:group-data-[size=default]/alert-dialog-content:has-data-[slot=alert-dialog-media]:grid-rows-[auto_1fr]", className),
			...props
		});
	}
	function AlertDialogFooter({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)("div", {
			"data-slot": "alert-dialog-footer",
			className: cn("-mx-4 -mb-4 flex flex-col-reverse gap-2 rounded-b-xl border-t bg-muted/50 p-4 group-data-[size=sm]/alert-dialog-content:grid group-data-[size=sm]/alert-dialog-content:grid-cols-2 sm:flex-row sm:justify-end", className),
			...props
		});
	}
	function AlertDialogTitle({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)(AlertDialog$1.Title, {
			"data-slot": "alert-dialog-title",
			className: cn("font-heading text-base font-medium sm:group-data-[size=default]/alert-dialog-content:group-has-data-[slot=alert-dialog-media]/alert-dialog-content:col-start-2", className),
			...props
		});
	}
	function AlertDialogDescription({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)(AlertDialog$1.Description, {
			"data-slot": "alert-dialog-description",
			className: cn("text-sm text-balance text-muted-foreground md:text-pretty *:[a]:underline *:[a]:underline-offset-3 *:[a]:hover:text-foreground", className),
			...props
		});
	}
	function AlertDialogAction({ className, variant = "default", size = "default", ...props }) {
		return (0, import_jsx_runtime.jsx)(Button, {
			variant,
			size,
			asChild: true,
			children: (0, import_jsx_runtime.jsx)(AlertDialog$1.Action, {
				"data-slot": "alert-dialog-action",
				className: cn(className),
				...props
			})
		});
	}
	function AlertDialogCancel({ className, variant = "outline", size = "default", ...props }) {
		return (0, import_jsx_runtime.jsx)(Button, {
			variant,
			size,
			asChild: true,
			children: (0, import_jsx_runtime.jsx)(AlertDialog$1.Cancel, {
				"data-slot": "alert-dialog-cancel",
				className: cn(className),
				...props
			})
		});
	}
	// src/lib/merge.ts
	var SHA$1 = /^[0-9a-f]{40}$/;
	function readyHead(context) {
		const imp = (context && typeof context === "object" ? context : {}).improvement;
		if (!imp || imp.stage !== "READY_TO_MERGE" || !Array.isArray(imp.history)) return null;
		for (let i = imp.history.length - 1; i >= 0; i--) {
			const row = imp.history[i];
			if (row && row.stage === "READY_TO_MERGE") {
				const c = row.evidence?.commit;
				return typeof c === "string" && SHA$1.test(c) ? c : null;
			}
		}
		return null;
	}
	var mergeNeedsYou = (needs, taskKey) => Array.isArray(needs) && needs.some((n) => n && n.evidence === "merge_outcome" && n.target?.key === taskKey);
	var canAuthorize = (head, typed) => head !== null && typed.trim() === head;
	var verdictTone = (v) => v === "APPROVE" ? "success" : v === "REJECT" ? "danger" : "warning";
	var elsewhere = (r, head) => head === null ? `Head ${r.head.slice(0, 12)} of this PR, under ${r.task}` : r.head === head ? `This head, under ${r.task}: it counts here too` : `Another head of this PR (${r.head.slice(0, 12)}, ${r.task}): it does not count for this one`;
	var reviewProblem = (e, head) => {
		if (e === void 0) return "Reading the merge host's reviews…";
		if (e === null) return "The merge host's reviews could not be read. Without a merge host, merge the PR yourself (scripts/merge-pr; GitHub refuses it while only the merge App may change main).";
		if (e.head !== head) return "The merge host's reviews of this head could not be read yet.";
		if (e.calls.some((c) => c.head === head)) return "A merge call for this head is already on record: no new authorization is accepted. Its outcome is shown above.";
		switch (e.denial) {
			case null: return null;
			case "merge_review_missing":
				if (e.reviews.some((r) => r.why?.startsWith("UNREVIEWABLE"))) return "This change cannot be reviewed: close the PR and continue in a new task.";
				if (e.reviews.some((r) => r.why?.startsWith("NOT_ASKED (the answer of"))) return "The answer to a review of this commit was lost and may have been a rejection: close the PR and continue in a new task.";
				if (e.host === "disabled") return "The merge host is not enabled or not running, so it reviews nothing: enable it, or merge the PR yourself (scripts/merge-pr; GitHub refuses it while only the merge App may change main).";
				if (e.host === "paused") return "Agents are paused: the merge host reviews this head when they are resumed.";
				return "Waiting for the merge host's own reviews of this head.";
			case "merge_review_rejected": return "A reviewer rejected this head: it cannot be merged. Close the PR and continue in a new task.";
			case "merge_review_interrupted": return "A review of this commit under another task is under way, or its answer was lost and may have been a rejection. If this stays for 15 minutes, close the PR and continue in a new task.";
			case "merge_review_changed": return "The task's objective, criteria or PR changed after the review: restore them, or close the PR and continue in a new task.";
			default: return "The merge authority records cannot be read.";
		}
	};
	var mainChange = (evidence) => {
		const m = typeof evidence === "string" ? /^main_change ([0-9a-f]{40}) ([0-9]{1,16})$/.exec(evidence) : null;
		return m ? {
			commit: m[1],
			found: Number(m[2])
		} : null;
	};
	var mainBaseline = (evidence) => {
		const m = typeof evidence === "string" ? /^main_baseline ([0-9a-f]{40}) ([0-9a-f]{40}) ([0-9]{1,16})$/.exec(evidence) : null;
		return m ? {
			checked: m[1],
			head: m[2],
			found: Number(m[3])
		} : null;
	};
	var mainCall = (evidence) => {
		const m = typeof evidence === "string" ? /^main_call ([1-9][0-9]{0,8}) ([0-9a-f]{40}) (closed|other_base|late) ([0-9]{1,16})$/.exec(evidence) : null;
		return m ? {
			pr: Number(m[1]),
			head: m[2],
			outcome: m[3],
			found: Number(m[4])
		} : null;
	};
	var CALL_SEEN = {
		closed: "Do this only after you saw on GitHub that the PR is closed and not merged. The warning comes back if it is reopened, or if this merge call still completes.",
		other_base: "Do this only after you reviewed that merge on GitHub. A later push of it to main is still reported.",
		late: "Do this only after you reviewed that merge on GitHub, and reverted it there if you did not want it."
	};
	var hostLabel = (h) => {
		switch (h.state) {
			case "enabled": return h.github_read === "ok" ? "Enabled" : "Enabled; GitHub not read yet";
			case "paused": return "Paused with the agents";
			case "cooling": return "Waiting after a failed App authentication";
			case "github_unreadable": return "Cannot read GitHub";
			case "disabled": return h.running !== true ? "No heartbeat: not running, or busy for more than 3 minutes" : h.github_read === "ok" ? "Running, disabled; reads GitHub" : h.github_read === "failed" ? "Running, disabled; cannot read GitHub" : "Running, disabled; GitHub not read yet";
			default: return "Not reported";
		}
	};
	var hostTone = (h) => {
		if (h.state === "enabled") return h.github_read === "ok" ? "success" : "warning";
		if (h.state === "github_unreadable") return "danger";
		return h.state === "disabled" && h.github_read !== "failed" ? "neutral" : "warning";
	};
	var mergeIntro = (head, unsettled) => unsettled ? `An earlier merge of this task needs you (see Needs you).${head === null ? " No new merge can be authorized here." : ""}` : head === null ? "No head of this task is ready to merge." : "Authorizes the merge of exactly this head. The merge host merges nothing without it.";
	var liveNote = (n, head, now) => n !== null && (n.until === null ? n.head === head || head === null : n.head === head && Date.parse(n.until) > now) ? n.text : null;
	var mergeBody = (head, typed, minutes = 15) => ({
		head_sha: head,
		typed_head: typed.trim(),
		minutes
	});
	var nextStep = (g) => {
		const until = `Merge authorized until ${when(g.expires_at)}`;
		switch (g.executor) {
			case "enabled": return `${until}. The merge host tries it on its next passes, usually within a minute; a refusal is shown under Needs you.`;
			case "paused": return `${until}, but agents are paused: nothing merges until they are resumed.`;
			case "cooling": return `${until}. The merge App failed to authenticate; the host retries in a few minutes.`;
			case "github_unreadable": return `${until}, but the merge host cannot read GitHub: nothing merges until it can.`;
			default: return `${until}, but the merge host is not enabled or not running (or busy for more than 3 minutes): enable it, or merge the PR yourself (scripts/merge-pr; GitHub refuses it while only the merge App may change main).`;
		}
	};
	var revokeTitle = (taskKey, r) => r.revoked ? `${taskKey}: merge authorization revoked` : `${taskKey}: nothing to revoke`;
	var ATTEMPTS = [
		null,
		"IN_FLIGHT",
		"UNRESOLVED",
		"RETIRED",
		"MERGED_UNRECORDED",
		"MERGED",
		"NOT_MERGED"
	];
	var revokeOutcome = (r) => !ATTEMPTS.includes(r.attempt) ? `${r.revoked ? "Merge authorization revoked" : "No live merge authorization was found"}. Whether a merge had already started could not be read: check the PR on GitHub and Needs you.` : !r.revoked && r.attempt !== "IN_FLIGHT" && r.attempt !== "UNRESOLVED" ? "Nothing to revoke: no live merge authorization for this task." : r.attempt === null ? "Merge authorization revoked before any merge started." : r.attempt === "IN_FLIGHT" || r.attempt === "UNRESOLVED" ? "The grant was already spent: a merge call not yet made will not be made; one already made is settled from GitHub, and shown under Needs you until it is." : r.attempt === "RETIRED" ? "Merge attempt retired: this task is abandoned and accepts no new merge authorization. Continue in a new task and do not reopen the PR; a late merge is still shown under Needs you." : r.attempt === "MERGED_UNRECORDED" ? "Handed to your merge review: GitHub shows it merged, and it is held as not recorded." : r.attempt === "MERGED" ? "Revoked after the merge had already completed on GitHub." : "Revoked; the merge was not made.";
	// src/components/ui/input.tsx
	function Input({ className, type, ...props }) {
		return (0, import_jsx_runtime.jsx)("input", {
			type,
			"data-slot": "input",
			className: cn("h-8 w-full min-w-0 rounded-lg border border-input bg-transparent px-2.5 py-1 text-base transition-colors outline-none file:inline-flex file:h-6 file:border-0 file:bg-transparent file:text-sm file:font-medium file:text-foreground placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 disabled:pointer-events-none disabled:cursor-not-allowed disabled:bg-input/50 disabled:opacity-50 aria-invalid:border-destructive aria-invalid:ring-3 aria-invalid:ring-destructive/20 md:text-sm dark:bg-input/30 dark:disabled:bg-input/80 dark:aria-invalid:border-destructive/50 dark:aria-invalid:ring-destructive/40", className),
			...props
		});
	}
	// src/pages/merge.tsx
	var NAME = {
		claude: "Claude",
		codex: "Codex"
	};
	var VERDICT = {
		APPROVE: "Approved",
		REJECT: "Rejected"
	};
	function Verdict({ provider, verdict, where, why, findings }) {
		return (0, import_jsx_runtime.jsxs)("div", {
			className: "grid gap-1 px-4 py-3 text-[13px]",
			children: [
				(0, import_jsx_runtime.jsxs)("div", {
					className: "flex flex-wrap items-center justify-between gap-x-3 gap-y-1",
					children: [(0, import_jsx_runtime.jsx)("span", {
						className: "font-medium",
						children: NAME[provider] ?? provider
					}), (0, import_jsx_runtime.jsx)(Status, {
						value: verdict,
						label: verdict ? VERDICT[verdict] ?? humanize(verdict) : "No verdict yet",
						tone: verdictTone(verdict)
					})]
				}),
				where && (0, import_jsx_runtime.jsx)(Muted, {
					className: "text-xs [overflow-wrap:anywhere]",
					children: where
				}),
				why && (0, import_jsx_runtime.jsx)(Muted, {
					className: "text-xs [overflow-wrap:anywhere]",
					children: why
				}),
				!!findings?.length && (0, import_jsx_runtime.jsx)("ul", {
					className: "grid list-disc gap-1 pl-4 text-xs text-muted-foreground [overflow-wrap:anywhere]",
					children: findings.map((f, i) => (0, import_jsx_runtime.jsx)("li", { children: f }, i))
				})
			]
		});
	}
	function MergePanel({ taskKey, status, context }) {
		const { data } = useDesk();
		const head = status === "REVIEW" ? readyHead(context) : null;
		const unsettled = mergeNeedsYou(data?.needs_you, taskKey);
		const [typed, setTyped] = (0, import__desk_react.useState)("");
		const [busy, setBusy] = (0, import__desk_react.useState)(null);
		const [note, setNote] = (0, import__desk_react.useState)(null);
		const [error, setError] = (0, import__desk_react.useState)(null);
		const [evidence, setEvidence] = (0, import__desk_react.useState)();
		const shown = head !== null || unsettled;
		(0, import__desk_react.useEffect)(() => {
			let live = true;
			if (shown) api(`/tasks/${taskKey}/merge`).then((e) => {
				if (live) setEvidence(e);
			}, () => {
				if (live) setEvidence(null);
			});
			return () => {
				live = false;
			};
		}, [
			taskKey,
			head,
			shown,
			data
		]);
		const said = liveNote(note, head, Date.now());
		if (!shown && said === null) return null;
		const problem = reviewProblem(evidence, head);
		const judged = evidence?.reviews.find((r) => r.contract)?.contract;
		const send = async (kind, call) => {
			if (busy) return;
			setBusy(kind);
			setError(null);
			try {
				await call();
			} catch (e) {
				setError(refusal(e));
			} finally {
				setBusy(null);
			}
		};
		const revoke = () => send("revoke", async () => {
			const r = await api(`/tasks/${taskKey}/merge/revoke`, {});
			setNote({
				text: revokeOutcome(r),
				head,
				until: null
			});
			(r.revoked ? toast.success : toast)(revokeTitle(taskKey, r));
		});
		const authorize = () => {
			if (head === null || problem !== null || !canAuthorize(head, typed)) return;
			send("authorize", async () => {
				const g = await api(`/tasks/${taskKey}/merge`, mergeBody(head, typed));
				setNote({
					text: nextStep(g),
					head,
					until: g.expires_at
				});
				setTyped("");
				toast.success(`${taskKey} merge authorized`);
			});
		};
		const pr = evidence?.pr;
		return (0, import_jsx_runtime.jsxs)(Panel, {
			title: "Merge",
			description: mergeIntro(head, unsettled),
			children: [
				(head !== null || pr != null) && (0, import_jsx_runtime.jsx)("div", {
					className: "px-4 py-3",
					children: (0, import_jsx_runtime.jsx)(Facts, { items: [
						...head !== null ? [["Head", (0, import_jsx_runtime.jsx)("span", {
							className: "font-mono text-xs break-all",
							children: head
						}, "h")]] : [],
						...pr != null ? [["Pull request", (0, import_jsx_runtime.jsxs)("a", {
							className: "inline-flex items-center gap-1 rounded-sm font-medium underline-offset-2 hover:underline focus-visible:underline focus-visible:ring-2 focus-visible:ring-ring/60 focus-visible:outline-none",
							href: `https://github.com/Seerxo/Acthelm/pull/${pr}`,
							target: "_blank",
							rel: "noreferrer",
							children: [
								"PR #",
								pr,
								(0, import_jsx_runtime.jsx)(ExternalLink, {
									className: "size-3",
									"aria-hidden": true
								}),
								(0, import_jsx_runtime.jsx)("span", {
									className: "sr-only",
									children: "(opens GitHub)"
								})
							]
						}, "p")]] : [],
						...judged ? [["Reviewed against", `${judged.objective} · ${judged.success_criteria}`]] : []
					] })
				}),
				head !== null && evidence?.reviews.map((r) => (0, import_jsx_runtime.jsx)(Verdict, { ...r }, r.provider)),
				evidence?.rejected_elsewhere.map((r) => (0, import_jsx_runtime.jsx)(Verdict, {
					provider: r.provider,
					verdict: r.verdict ?? "UNREADABLE",
					where: elsewhere(r, head),
					findings: r.findings
				}, `${r.task}-${r.head}-${r.provider}`)),
				evidence?.calls.map((c) => (0, import_jsx_runtime.jsxs)("div", {
					className: "flex flex-wrap items-center justify-between gap-x-3 gap-y-1 px-4 py-3 text-[13px]",
					children: [(0, import_jsx_runtime.jsxs)("span", { children: [
						"Merge call for ",
						(0, import_jsx_runtime.jsx)("span", {
							className: "font-mono text-xs",
							children: c.head.slice(0, 12)
						}),
						c.by && (0, import_jsx_runtime.jsxs)(Muted, { children: [" by ", c.by] }),
						c.at && (0, import_jsx_runtime.jsxs)(Muted, { children: [" · ", (0, import_jsx_runtime.jsxs)("span", {
							title: when(c.at),
							children: [ago(c.at), " ago"]
						})] })
					] }), (0, import_jsx_runtime.jsx)(Status, {
						value: c.state,
						tone: c.state === "MERGED" ? "success" : "warning"
					})]
				}, c.head)),
				(0, import_jsx_runtime.jsxs)("div", {
					className: "grid gap-3 px-4 py-4",
					children: [
						said && (0, import_jsx_runtime.jsx)("p", {
							role: "status",
							className: "text-[13px] [overflow-wrap:anywhere]",
							children: said
						}),
						head !== null && problem && (0, import_jsx_runtime.jsx)("p", {
							role: evidence === void 0 ? "status" : void 0,
							className: evidence === void 0 ? "text-[13px] text-muted-foreground" : "text-[13px] text-warning",
							children: problem
						}),
						head !== null && (0, import_jsx_runtime.jsxs)("label", {
							className: "grid gap-1.5 text-[13px] font-medium",
							children: ["Type the exact head to confirm. The authorization is valid for 15 minutes", (0, import_jsx_runtime.jsx)(Input, {
								id: "merge-typed",
								className: "font-mono font-normal",
								value: typed,
								onChange: (e) => setTyped(e.target.value),
								autoComplete: "off",
								spellCheck: false
							})]
						}),
						(0, import_jsx_runtime.jsxs)("div", {
							className: "flex flex-wrap gap-2 max-sm:[&>*]:flex-1",
							children: [head !== null && (0, import_jsx_runtime.jsxs)(Button, {
								className: "h-9",
								disabled: busy !== null || problem !== null || !canAuthorize(head, typed),
								onClick: authorize,
								children: [busy === "authorize" ? (0, import_jsx_runtime.jsx)(LoaderCircle, { className: "animate-spin" }) : (0, import_jsx_runtime.jsx)(GitMerge, {}), "Authorize merge"]
							}), (0, import_jsx_runtime.jsxs)(Button, {
								variant: "outline",
								className: "h-9 text-destructive hover:text-destructive",
								disabled: busy !== null,
								onClick: () => void revoke(),
								children: [busy === "revoke" ? (0, import_jsx_runtime.jsx)(LoaderCircle, { className: "animate-spin" }) : (0, import_jsx_runtime.jsx)(ShieldOff, {}), "Revoke merge authorization"]
							})]
						}),
						error && (0, import_jsx_runtime.jsx)("p", {
							role: "alert",
							className: "text-[13px] text-destructive [overflow-wrap:anywhere]",
							children: error
						}),
						head !== null && (0, import_jsx_runtime.jsx)("p", {
							className: "text-xs text-muted-foreground",
							children: "The merge is refused unless both reviews, CI on this exact head and the delivery evidence all hold."
						})
					]
				})
			]
		});
	}
	// src/lib/validate.ts
	var bad = (path, want) => {
		throw new Error(`Malformed response: "${path}" should be ${want}`);
	};
	var obj$1 = (v, path) => v && typeof v === "object" && !Array.isArray(v) ? v : bad(path, "an object");
	var str = (v, path) => typeof v === "string" ? v : bad(path, "a string");
	var num$1 = (v, path) => typeof v === "number" && Number.isFinite(v) ? v : bad(path, "a number");
	var bool$1 = (v, path) => typeof v === "boolean" ? v : bad(path, "a boolean");
	var strOrNull = (v, path) => v == null ? null : str(v, path);
	var list = (v, path, each) => Array.isArray(v) ? v.map((item, i) => each(item, `${path}[${i}]`)) : bad(path, "a list");
	var strings = (v, path) => list(v, path, str);
	var run = (v, at) => {
		const r = obj$1(v, at);
		return {
			...r,
			id: num$1(r.id, `${at}.id`),
			status: str(r.status, `${at}.status`),
			started_at: str(r.started_at, `${at}.started_at`),
			task: strOrNull(r.task, `${at}.task`),
			provider: strOrNull(r.provider, `${at}.provider`),
			ended_at: strOrNull(r.ended_at, `${at}.ended_at`),
			error: strOrNull(r.error, `${at}.error`),
			supervisor_verdict: strOrNull(r.supervisor_verdict, `${at}.supervisor_verdict`),
			supervisor_notes: strOrNull(r.supervisor_notes, `${at}.supervisor_notes`)
		};
	};
	var keyed = (v, at) => {
		const o = obj$1(v, at);
		return {
			...o,
			key: str(o.key, `${at}.key`),
			title: str(o.title, `${at}.title`),
			status: str(o.status, `${at}.status`)
		};
	};
	function checkTaskDetail(raw, key) {
		const t = obj$1(raw, "task");
		if (str(t.key, "task.key") !== key) bad("task.key", `${key}`);
		const origin = t.origin == null ? void 0 : (() => {
			const o = obj$1(t.origin, "task.origin");
			return {
				...o,
				by: str(o.by, "task.origin.by"),
				automatic: bool$1(o.automatic, "task.origin.automatic"),
				trigger: strOrNull(o.trigger, "task.origin.trigger"),
				reason: strOrNull(o.reason, "task.origin.reason")
			};
		})();
		const goal = t.goal == null ? null : (() => {
			const g = obj$1(t.goal, "task.goal");
			return {
				id: num$1(g.id, "task.goal.id"),
				title: str(g.title, "task.goal.title"),
				status: str(g.status, "task.goal.status")
			};
		})();
		const sup = t.supervisor == null ? null : (() => {
			const s = obj$1(t.supervisor, "task.supervisor");
			return {
				verdict: str(s.verdict, "task.supervisor.verdict"),
				notes: strOrNull(s.notes, "task.supervisor.notes")
			};
		})();
		return {
			...t,
			key,
			title: str(t.title, "task.title"),
			status: str(t.status, "task.status"),
			priority: str(t.priority, "task.priority"),
			risk: str(t.risk, "task.risk"),
			description: strOrNull(t.description, "task.description"),
			objective: strOrNull(t.objective, "task.objective"),
			success_criteria: strOrNull(t.success_criteria, "task.success_criteria"),
			assigned_agent: strOrNull(t.assigned_agent, "task.assigned_agent"),
			project: strOrNull(t.project, "task.project"),
			business_unit: strOrNull(t.business_unit, "task.business_unit"),
			result: strOrNull(t.result, "task.result"),
			error: strOrNull(t.error, "task.error"),
			approval_required: bool$1(t.approval_required, "task.approval_required"),
			dependencies: list(t.dependencies, "task.dependencies", (d, at) => {
				const o = obj$1(d, at);
				return {
					key: str(o.key, `${at}.key`),
					status: str(o.status, `${at}.status`)
				};
			}),
			runs: list(t.runs, "task.runs", run),
			origin,
			goal,
			supervisor: sup,
			created_at: str(t.created_at, "task.created_at"),
			started_at: strOrNull(t.started_at, "task.started_at"),
			completed_at: strOrNull(t.completed_at, "task.completed_at")
		};
	}
	function checkAgentDetail(raw, key) {
		const a = obj$1(raw, "agent");
		if (str(a.key, "agent.key") !== key) bad("agent.key", `${key}`);
		const id = obj$1(a.identity, "agent.identity");
		const cur = a.current_task == null ? null : keyed(a.current_task, "agent.current_task");
		return {
			...a,
			key,
			name: str(a.name, "agent.name"),
			role: str(a.role, "agent.role"),
			status: str(a.status, "agent.status"),
			current_task: cur,
			last_run: strOrNull(a.last_run, "agent.last_run"),
			last_success: strOrNull(a.last_success, "agent.last_success"),
			last_error: strOrNull(a.last_error, "agent.last_error"),
			identity: {
				description: str(id.description, "agent.identity.description"),
				capabilities: strings(id.capabilities, "agent.identity.capabilities"),
				skills: strings(id.skills, "agent.identity.skills"),
				allowed_tools: strings(id.allowed_tools, "agent.identity.allowed_tools")
			},
			triggers: list(a.triggers, "agent.triggers", (x, at) => {
				const o = obj$1(x, at);
				return {
					...o,
					type: str(o.type, `${at}.type`)
				};
			}),
			recent_tasks: list(a.recent_tasks, "agent.recent_tasks", keyed),
			recent_runs: a.recent_runs == null ? [] : list(a.recent_runs, "agent.recent_runs", run),
			recent_learnings: list(a.recent_learnings, "agent.recent_learnings", (x, at) => {
				const o = obj$1(x, at);
				return {
					title: str(o.title, `${at}.title`),
					lesson: str(o.lesson, `${at}.lesson`)
				};
			}),
			notebook: list(a.notebook, "agent.notebook", (x, at) => {
				const o = obj$1(x, at);
				return {
					note: str(o.note, `${at}.note`),
					refs: num$1(o.refs, `${at}.refs`),
					last_seen_at: str(o.last_seen_at, `${at}.last_seen_at`)
				};
			}),
			unattended_tasks: a.unattended_tasks == null ? void 0 : list(a.unattended_tasks, "agent.unattended_tasks", (x, at) => {
				const o = obj$1(x, at);
				return {
					task: str(o.task, `${at}.task`),
					status: str(o.status, `${at}.status`),
					reason: strOrNull(o.reason, `${at}.reason`),
					approval_required: bool$1(o.approval_required, `${at}.approval_required`)
				};
			})
		};
	}
	function checkMemory(raw) {
		const m = obj$1(raw, "memory");
		const tags = (v, at) => v == null || typeof v === "string" ? v ?? null : strings(v, at);
		if (m.permanent != null && typeof m.permanent !== "string") bad("memory.permanent", "a string or null");
		return {
			...m,
			permanent: m.permanent ?? null,
			decisions: list(m.decisions, "memory.decisions", (x, at) => {
				const o = obj$1(x, at);
				return {
					...o,
					key: str(o.key, `${at}.key`),
					title: str(o.title, `${at}.title`),
					decision: str(o.decision, `${at}.decision`),
					status: str(o.status, `${at}.status`),
					reason: strOrNull(o.reason, `${at}.reason`),
					approved_by: strOrNull(o.approved_by, `${at}.approved_by`),
					created_at: str(o.created_at, `${at}.created_at`)
				};
			}),
			learnings: list(m.learnings, "memory.learnings", (x, at) => {
				const o = obj$1(x, at);
				return {
					...o,
					id: num$1(o.id, `${at}.id`),
					title: str(o.title, `${at}.title`),
					lesson: str(o.lesson, `${at}.lesson`),
					tags: tags(o.tags, `${at}.tags`),
					created_at: str(o.created_at, `${at}.created_at`)
				};
			}),
			notes: list(m.notes, "memory.notes", (x, at) => {
				const o = obj$1(x, at);
				return {
					...o,
					note: str(o.note, `${at}.note`),
					refs: num$1(o.refs, `${at}.refs`),
					last_seen_at: str(o.last_seen_at, `${at}.last_seen_at`),
					promoted: bool$1(o.promoted, `${at}.promoted`),
					tags: tags(o.tags, `${at}.tags`)
				};
			})
		};
	}
	var BADGES = [
		"ACTIVE",
		"READY",
		"BLOCKED",
		"FAILED",
		"EXPIRED",
		"UNKNOWN",
		"NOT_VERIFIED"
	];
	var PREFLIGHT = [
		"PASS",
		"FAIL",
		"STALE",
		"NOT_VERIFIED"
	];
	var GRANT = [
		"ACTIVE",
		"CONSUMED",
		"EXPIRED",
		"DAILY_LIMIT",
		"INVALID",
		"REVOKED",
		"SHA_MISMATCH"
	];
	var CI = [
		"SUCCESS",
		"FAILURE",
		"PENDING",
		"STALE",
		"MERGED_OBSERVED"
	];
	var TASK_STATUS = [
		"IDEA",
		"BACKLOG",
		"READY",
		"QUEUED",
		"IN_PROGRESS",
		"WAITING_EXTERNAL",
		"WAITING_APPROVAL",
		"BLOCKED",
		"REVIEW",
		"FAILED",
		"DONE",
		"CANCELLED"
	];
	var NEXT_ACTION = [
		"check_deploy",
		"check_worker",
		"redeploy_one_sha",
		"resume_agents",
		"accept_host",
		"enable_code_write",
		"run_preflight",
		"review_task",
		"wait_daily_reset",
		"issue_authorization",
		"none"
	];
	var HEARTBEAT = [
		"HEALTHY",
		"STALE",
		"PAUSED",
		"DEGRADED",
		"NO_DATA"
	];
	var PIPELINE = [
		["PLANNED", "Planned"],
		["IMPLEMENTING", "Implementing"],
		["TESTING", "Testing"],
		["INDEPENDENT_REVIEW", "Independent review"],
		["PR_OPEN", "PR open"],
		["CI", "CI"],
		["READY_TO_MERGE", "Ready to merge"],
		["MERGED", "Merged"]
	];
	var KNOWN_STAGES = [
		"DETECTED",
		...PIPELINE.map(([k]) => k),
		"VERIFYING",
		"MEASURED",
		"ABANDONED"
	];
	var REPO_PR = "https://github.com/Seerxo/Acthelm/pull/";
	var obj = (v) => v && typeof v === "object" && !Array.isArray(v) ? v : {};
	var isObj = (v) => !!v && typeof v === "object" && !Array.isArray(v);
	var oneOf = (v, allowed) => typeof v === "string" && allowed.includes(v) ? v : "UNKNOWN";
	var sha = (v) => typeof v === "string" && /^[a-f0-9]{40}$/.test(v) ? v : null;
	var fingerprint = (v) => typeof v === "string" && /^[a-f0-9]{64}$/.test(v) ? v : null;
	var taskKey = (v) => typeof v === "string" && /^[A-Z]+-\d{1,6}$/.test(v) ? v : null;
	var bool = (v) => typeof v === "boolean" ? v : null;
	var count = (v) => typeof v === "number" && Number.isSafeInteger(v) && v >= 0 ? v : null;
	var num = (v) => typeof v === "number" && Number.isFinite(v) && v >= 0 ? v : null;
	var ts = (v) => typeof v === "string" && v.length <= 40 && !Number.isNaN(Date.parse(v)) ? v : null;
	var code = (v) => typeof v === "string" && /^[A-Za-z][A-Za-z0-9_]{0,63}$/.test(v) ? v : null;
	var path = (v) => typeof v === "string" && v.length <= 200 && /^[A-Za-z0-9_./-]+$/.test(v) && !v.includes("..") && !v.includes(":") ? v : null;
	var issuer = (v) => oneOf(v, ["founder", "operator"]);
	function grant(v) {
		return {
			status: oneOf(v.status, GRANT),
			source_sha: sha(v.source_sha),
			expires_at: ts(v.expires_at),
			issuer: issuer(v.issuer)
		};
	}
	function task(raw) {
		const t = obj(raw);
		const pr = isObj(t.pr) ? {
			number: count(t.pr.number) || null,
			head_sha: sha(t.pr.head_sha)
		} : null;
		const ci = isObj(t.ci) ? {
			state: t.ci.state === null ? null : oneOf(t.ci.state, CI),
			sha: sha(t.ci.sha)
		} : null;
		const stage = t.stage === null || t.stage === void 0 ? null : oneOf(t.stage, KNOWN_STAGES);
		const tv = t.test_verdict;
		const rv = t.reviewer_verdict;
		return {
			key: taskKey(t.key),
			status: oneOf(t.status, TASK_STATUS),
			stage,
			history: Array.isArray(t.history) ? t.history.map((h) => ({
				stage: oneOf(obj(h).stage, KNOWN_STAGES),
				at: ts(obj(h).at)
			})) : null,
			attempts: count(t.attempts),
			retry_count: count(t.retry_count),
			repairs: count(t.repairs),
			started_at: ts(t.started_at),
			updated_at: ts(t.updated_at),
			test_verdict: tv === "PASSED" || tv === "FAILED" ? tv : null,
			reviewer_verdict: rv === null || rv === void 0 ? null : oneOf(rv, [
				"APPROVED",
				"UNVERIFIED",
				"REJECTED"
			]),
			tested_fingerprint: fingerprint(t.tested_fingerprint),
			reviewed_fingerprint: fingerprint(t.reviewed_fingerprint),
			fingerprint_match: bool(t.fingerprint_match),
			pr,
			ci,
			last_outcome: code(t.last_outcome),
			failure_category: code(t.failure_category),
			needs_founder: bool(t.needs_founder)
		};
	}
	function parseStageC(raw) {
		const r = obj(raw);
		const rt = obj(r.runtime), acc = obj(rt.acceptance), pre = obj(rt.preflight);
		const auth = obj(r.authorizations), mh = obj(r.merge_host);
		const m = obj(r.metrics), mt = obj(m.tasks), ma = obj(m.attempts);
		const one = isObj(auth.one_task) ? {
			...grant(auth.one_task),
			task_key: taskKey(auth.one_task.task_key)
		} : auth.one_task === null ? null : void 0;
		const s = isObj(auth.standing) ? auth.standing : null;
		const standing = s ? {
			...grant(s),
			paths: Array.isArray(s.paths) ? s.paths.map(path).filter((p) => p !== null) : null,
			max_per_day: count(s.max_per_day),
			used_today: count(s.used_today),
			remaining_today: count(s.remaining_today),
			revoked: bool(s.revoked)
		} : auth.standing === null ? null : void 0;
		const calls = isObj(m.model_calls) ? m.model_calls.total : null;
		const last = isObj(r.last_ready_pr) ? r.last_ready_pr : null;
		return {
			version_ok: r.version === 1,
			generated_at: ts(r.generated_at),
			state: oneOf(r.state, BADGES),
			blockers: Array.isArray(r.blockers) ? r.blockers.map((b) => code(b) ?? "unrecognised_blocker") : null,
			next_action: oneOf(r.next_action, NEXT_ACTION),
			last_ready_pr: last ? {
				task_key: taskKey(last.task_key),
				number: count(last.number) || null,
				head_sha: sha(last.head_sha),
				stage: oneOf(last.stage, ["READY_TO_MERGE", "MERGED"])
			} : null,
			runtime: {
				api_sha: sha(rt.api_sha),
				worker_sha: sha(rt.worker_sha),
				reasoner_sha: sha(rt.reasoner_sha),
				sha_agree: bool(rt.sha_agree),
				worker_heartbeat: oneOf(rt.worker_heartbeat, HEARTBEAT),
				write_enabled: bool(rt.write_enabled),
				worker_ready: bool(rt.worker_ready),
				agents_paused: bool(rt.agents_paused),
				acceptance: {
					source_sha: sha(acc.source_sha),
					accepted_at: ts(acc.accepted_at),
					valid: bool(acc.valid)
				},
				preflight: {
					status: oneOf(pre.status, PREFLIGHT),
					checked_at: ts(pre.checked_at),
					source_sha: sha(pre.source_sha)
				},
				host_facts: "NOT_VERIFIED"
			},
			merge_host: {
				state: oneOf(mh.state, [
					"enabled",
					"disabled",
					"paused",
					"cooling",
					"github_unreadable"
				]),
				running: bool(mh.running),
				github_read: mh.github_read === "ok" || mh.github_read === "failed" ? mh.github_read : null,
				heartbeat_at: ts(mh.heartbeat_at)
			},
			authorizations: {
				one_task: one,
				standing
			},
			tasks: Array.isArray(r.tasks) ? r.tasks.map(task) : null,
			metrics: {
				tasks: {
					started: count(mt.started),
					reached_ready_to_merge: count(mt.reached_ready_to_merge),
					stopped: count(mt.stopped),
					in_progress: count(mt.in_progress),
					abandoned: count(mt.abandoned)
				},
				attempts: {
					total: count(ma.total),
					failed: count(ma.failed)
				},
				model_calls: count(calls),
				minutes: num(m.minutes),
				tokens: count(m.tokens),
				usd_recorded: num(m.usd_recorded),
				quota_stops: count(m.quota_stops),
				truncated: bool(m.truncated)
			}
		};
	}
	var BADGE_TONE = {
		ACTIVE: "info",
		READY: "success",
		BLOCKED: "danger",
		FAILED: "danger",
		EXPIRED: "warning",
		UNKNOWN: "warning",
		NOT_VERIFIED: "warning"
	};
	var BADGE_LABEL = {
		ACTIVE: "Active",
		READY: "Ready",
		BLOCKED: "Blocked",
		FAILED: "Failed",
		EXPIRED: "Expired",
		UNKNOWN: "Unknown",
		NOT_VERIFIED: "Not verified"
	};
	var v = (badge, label = BADGE_LABEL[badge]) => ({
		badge,
		label
	});
	var short$1 = (s, n = 7) => s ? s.slice(0, n) : null;
	var prHref = (n) => typeof n === "number" && Number.isSafeInteger(n) && n > 0 ? REPO_PR + n : null;
	var na = (n, fmt = String) => n === null ? "n/a" : fmt(n);
	function preflightView(p) {
		return p.status === "PASS" ? v("READY", "Passed") : p.status === "FAIL" ? v("FAILED") : p.status === "STALE" ? v("NOT_VERIFIED", "Stale") : v(p.status === "NOT_VERIFIED" ? "NOT_VERIFIED" : "UNKNOWN");
	}
	var acceptanceView = (valid) => valid === true ? v("READY", "Accepted") : valid === false ? v("BLOCKED", "Not valid") : v("NOT_VERIFIED", "Not recorded");
	var workerReadyView = (ready) => ready === true ? v("READY") : ready === false ? v("BLOCKED", "Not ready") : v("NOT_VERIFIED");
	var driftView = (rt) => !rt.api_sha || !rt.worker_sha ? v("UNKNOWN") : rt.api_sha !== rt.worker_sha ? v("BLOCKED", "Drift: API and worker differ") : rt.sha_agree === false ? v("BLOCKED", "SHA disagreement reported") : v("NOT_VERIFIED", "API = worker; reasoner not verified");
	var heartbeatView = (h) => h === "HEALTHY" ? v("ACTIVE", "Healthy") : h === "PAUSED" ? v("BLOCKED", "Paused") : h === "DEGRADED" ? v("FAILED", "Degraded") : h === "STALE" ? v("UNKNOWN", "Stale heartbeat") : h === "NO_DATA" ? v("UNKNOWN", "No heartbeat") : v("UNKNOWN");
	function grantView(g) {
		if (g === null) return v("UNKNOWN", "None issued");
		if (g === void 0) return v("UNKNOWN");
		return {
			ACTIVE: v("ACTIVE"),
			EXPIRED: v("EXPIRED"),
			REVOKED: v("BLOCKED", "Revoked"),
			CONSUMED: v("BLOCKED", "Consumed"),
			DAILY_LIMIT: v("BLOCKED", "Daily limit reached"),
			SHA_MISMATCH: v("BLOCKED", "Other deploy (SHA mismatch)"),
			INVALID: v("BLOCKED", "Invalid"),
			UNKNOWN: v("UNKNOWN")
		}[g.status];
	}
	var isRevoked = (s) => !!s && s.status === "REVOKED" && s.revoked === true;
	var canRevokeStanding = (s) => s !== null && !isRevoked(s);
	function standingRevokeMessage(result) {
		const revoked = obj(result).revoked;
		if (typeof revoked !== "boolean") throw new Error("Invalid standing revoke response");
		return revoked ? "Standing authorization revoked" : "No live standing grant — nothing was revoked";
	}
	function ciView(t) {
		const ci = t.ci, head = t.pr?.head_sha ?? null;
		const out = (kind, label, tone) => ({
			kind,
			label,
			tone,
			sha: ci?.sha ?? null
		});
		if (!t.pr) return out("none", "No PR yet", "neutral");
		if (!ci || ci.state === null) return out("none", "No CI result recorded", "neutral");
		if (ci.state === "MERGED_OBSERVED") return out("observed", "Observed after merge", "neutral");
		if (ci.state === "STALE" || ci.sha !== null && head !== null && ci.sha !== head) return out("outdated", "CI on outdated SHA", "warning");
		if (ci.state === "FAILURE") return out("failed", "CI failed", "danger");
		if (ci.state === "PENDING") return out("running", "CI running", "info");
		if (ci.state === "SUCCESS") return ci.sha && head && ci.sha === head ? out("passed", "CI passed on PR head", "success") : out("outdated", "CI on outdated SHA", "warning");
		return out("unknown", "CI state unknown", "warning");
	}
	function reviewView(t) {
		if (t.reviewer_verdict === "REJECTED") return v("FAILED", "Rejected");
		if (t.reviewer_verdict === "APPROVED") return fingerprintOk(t) ? v("READY", "Approved") : v("NOT_VERIFIED", "Approved, fingerprint not verified");
		if (t.reviewer_verdict === "UNVERIFIED") return v("NOT_VERIFIED");
		return t.reviewer_verdict === null ? v("UNKNOWN", "No verdict") : v("UNKNOWN");
	}
	var fingerprintOk = (t) => t.fingerprint_match === true && !!t.tested_fingerprint && t.tested_fingerprint === t.reviewed_fingerprint;
	var testView = (t) => t.test_verdict === "PASSED" ? v("READY", "Passed") : t.test_verdict === "FAILED" ? v("FAILED") : v("UNKNOWN", "Not recorded");
	var privacyGateLabel = (code) => code === "PRIVACY_GATE_BLOCKED" ? "Privacy check blocked publication" : code === "PRIVACY_GATE_ERROR" ? "Privacy verification could not complete" : null;
	function steps(t) {
		const current = KNOWN_STAGES.indexOf(t.stage ?? "UNKNOWN") - 1;
		const history = t.history ?? [];
		const stages = history.map((h) => h.stage);
		const intact = history.length > 0 && stages.at(-1) === t.stage && history.every((h, i) => h.stage !== "UNKNOWN" && h.at !== null && (i === 0 || Date.parse(h.at) >= Date.parse(history[i - 1].at ?? "")));
		const tested = t.test_verdict === "PASSED";
		const reviewed = tested && reviewView(t).badge === "READY";
		const published = reviewed && prHref(t.pr?.number) !== null && !!t.pr?.head_sha;
		const checked = published && ciView(t).kind === "passed";
		const evidence = [
			true,
			true,
			tested,
			reviewed,
			published,
			checked,
			checked,
			checked
		];
		return PIPELINE.map(([key, label], j) => {
			let state = "unknown";
			const at = stages.lastIndexOf(key);
			if (t.ci?.state === "MERGED_OBSERVED" && j >= 5) state = "observed";
			else if (t.status !== "UNKNOWN" && intact && current >= -1 && t.stage !== "ABANDONED") {
				if (j > current) state = "pending";
				else if (j === current && (t.status === "FAILED" || t.status === "BLOCKED")) state = "failed";
				else if (at >= 0) {
					if (j === current && key !== "READY_TO_MERGE" && key !== "MERGED") state = t.status === "IN_PROGRESS" ? "in_progress" : "unknown";
					else if (j === current || stages.lastIndexOf(KNOWN_STAGES[j + 2]) > at) state = evidence[j] && !(j === current && t.status === "CANCELLED") ? "completed" : "not_verified";
				}
			}
			return {
				key,
				label,
				state
			};
		});
	}
	var BLOCKER = {
		api_sha_unknown: "API commit not reported",
		worker_sha_unknown: "Worker commit not reported",
		sha_mismatch: "API and worker run different commits",
		worker_not_healthy: "Worker heartbeat not healthy",
		agents_paused: "Agents are paused",
		write_disabled: "Code-write flag is off",
		worker_not_ready: "Worker reports not ready",
		host_not_accepted: "Host acceptance missing or not valid for this commit",
		no_authorization: "No Stage C authorization issued",
		task_needs_founder: "A task needs you",
		unrecognised_blocker: "Unrecognised blocker (not shown)"
	};
	var FAMILY = [
		["one_task_", "One-task authorization"],
		["standing_", "Standing authorization"],
		["preflight_", "Preflight"]
	];
	function blockerLabel(c) {
		if (BLOCKER[c]) return BLOCKER[c];
		const f = FAMILY.find(([p]) => c.startsWith(p));
		return f ? `${f[1]}: ${c.slice(f[0].length).replaceAll("_", " ")}` : c;
	}
	var ACTION = {
		check_deploy: "Check the deployed API commit",
		check_worker: "Check the worker and its heartbeat",
		redeploy_one_sha: "Redeploy so the API and worker run the same commit",
		resume_agents: "Resume agents when you want autonomous work to continue",
		accept_host: "Run the host acceptance for the deployed commit",
		enable_code_write: "Enable code writes on the host only if you intend Stage C to run",
		run_preflight: "Wait for or rerun the watchdog preflight on the host",
		review_task: "Review the task that needs you (merge a READY_TO_MERGE PR, or inspect a blocked or failed one)",
		wait_daily_reset: "Wait for the standing authorization's daily limit to reset",
		issue_authorization: "Issue a new Stage C authorization from the host if you want work to continue",
		none: null,
		UNKNOWN: "Next action unknown: not reported or unrecognised"
	};
	var nextAction = (s) => ACTION[s.next_action];
	var lastReadyPr = (s) => s.last_ready_pr && s.last_ready_pr.stage !== "UNKNOWN" && prHref(s.last_ready_pr.number) ? s.last_ready_pr : null;
	function readFreshness(s, fetchedAt, now, failed) {
		const generated = Date.parse(s.generated_at ?? "");
		if (![
			generated,
			fetchedAt,
			now
		].every(Number.isFinite) || now < fetchedAt || generated - fetchedAt > 3e4) return { freshness: "UNKNOWN" };
		return { freshness: failed || now - fetchedAt > 9e4 || Math.max(0, now - generated) > 9e4 ? "STALE" : "VERIFIED" };
	}
	var offerRevokeOnFailure = (kind) => kind === "error" || kind === "unavailable";
	function loadError(e) {
		if (!(e instanceof ApiError)) return "error";
		if (e.signIn || e.status === 401) return "signed_out";
		return e.status === 403 ? "forbidden" : e.status === 404 ? "unavailable" : "error";
	}
	// src/lib/stage-c-grant.ts
	var SHA = /^[0-9a-f]{40}$/;
	var KEY = /^[A-Z]+-\d{1,6}$/;
	function deployed(api, worker) {
		if (!api || !worker || !SHA.test(api) || !SHA.test(worker)) return {
			sha: null,
			problem: "deployed commit unknown"
		};
		if (api !== worker) return {
			sha: null,
			problem: "the API and the worker do not run the same commit"
		};
		return {
			sha: api,
			problem: null
		};
	}
	function scopePaths(context) {
		const p = (context?.stage_c)?.paths;
		if (!Array.isArray(p) || p.length < 1 || p.length > 20 || !p.every((x) => typeof x === "string" && x.length > 0) || new Set(p).size !== p.length) return null;
		return [...p];
	}
	function grantPreview(task, rt, minutes) {
		const d = deployed(rt?.api.git_sha, rt?.worker.git_sha);
		const paths = scopePaths(task.context);
		const okMinutes = Number.isInteger(minutes) && minutes >= 1 && minutes <= 60;
		const problem = !KEY.test(task.key) ? "invalid task key" : d.problem ?? (paths ? null : "the task names no valid files to change") ?? (okMinutes ? null : "minutes must be 1–60");
		return {
			taskKey: task.key,
			sha: d.sha,
			paths,
			problem
		};
	}
	function grantRequest(p, minutes) {
		return p.problem || !p.sha || !p.paths ? null : {
			task_key: p.taskKey,
			minutes,
			expected_sha: p.sha,
			expected_paths: p.paths
		};
	}
	function acceptancePreview(rt) {
		const d = deployed(rt.api_sha, rt.worker_sha);
		if (d.problem) return {
			sha: null,
			problem: d.problem.includes("same") ? "the API and the worker do not run the same commit" : d.problem
		};
		if (rt.acceptance.valid === true && rt.acceptance.source_sha === d.sha) return {
			sha: d.sha,
			problem: "already accepted"
		};
		return {
			sha: d.sha,
			problem: null
		};
	}
	function scopeChanged(shown, live) {
		return shown.taskKey !== live.taskKey || shown.sha !== live.sha || JSON.stringify(shown.paths ?? null) !== JSON.stringify(live.paths ?? null);
	}
	function confirmedGrantRequest(shown, live, minutes) {
		return shown === null || scopeChanged(shown, live) ? null : grantRequest({
			...shown,
			problem: live.problem
		}, minutes);
	}
	// src/components/controls.tsx
	var HIGH_RISK = ["HIGH", "CRITICAL"];
	function HighRiskApprove({ a, onConfirm, trigger }) {
		const [typed, setTyped] = (0, import__desk_react.useState)("");
		return (0, import_jsx_runtime.jsxs)(AlertDialog, {
			onOpenChange: () => setTyped(""),
			children: [(0, import_jsx_runtime.jsx)(AlertDialogTrigger, {
				asChild: true,
				children: trigger
			}), (0, import_jsx_runtime.jsxs)(AlertDialogContent, {
				className: "border-warning/40",
				children: [(0, import_jsx_runtime.jsxs)(AlertDialogHeader, { children: [(0, import_jsx_runtime.jsxs)(AlertDialogTitle, {
					className: "flex items-center gap-2",
					children: [(0, import_jsx_runtime.jsx)(TriangleAlert, { className: "size-4 text-warning" }), "High-risk approval"]
				}), (0, import_jsx_runtime.jsx)(AlertDialogDescription, {
					asChild: true,
					children: (0, import_jsx_runtime.jsxs)("div", {
						className: "grid gap-3 text-sm",
						children: [
							(0, import_jsx_runtime.jsx)("p", {
								className: "text-foreground",
								children: a.action
							}),
							(0, import_jsx_runtime.jsx)(Facts, { items: [
								["Risk", (0, import_jsx_runtime.jsx)(Status, { value: a.risk }, "risk")],
								["If approved", a.expected_effect || "Not recorded"],
								["Rollback", a.rollback || "Not recorded"]
							] }),
							(0, import_jsx_runtime.jsxs)("label", {
								className: "grid gap-1.5 text-muted-foreground",
								children: [(0, import_jsx_runtime.jsxs)("span", { children: [
									"Type ",
									(0, import_jsx_runtime.jsx)("span", {
										className: "font-mono text-foreground",
										children: a.key
									}),
									" to approve"
								] }), (0, import_jsx_runtime.jsx)(Input, {
									value: typed,
									onChange: (e) => setTyped(e.target.value),
									autoComplete: "off",
									spellCheck: false,
									"aria-label": `Type ${a.key} to approve`
								})]
							})
						]
					})
				})] }), (0, import_jsx_runtime.jsxs)(AlertDialogFooter, { children: [(0, import_jsx_runtime.jsx)(AlertDialogCancel, { children: "Cancel" }), (0, import_jsx_runtime.jsxs)(AlertDialogAction, {
					className: "min-h-10",
					disabled: typed.trim() !== a.key,
					onClick: onConfirm,
					children: ["Approve ", a.key]
				})] })]
			})]
		});
	}
	function ApprovalDecision({ a, compact }) {
		const { act } = useDesk();
		const [busy, setBusy] = (0, import__desk_react.useState)(null);
		const decide = async (granted) => {
			setBusy(granted ? "approve" : "reject");
			await act(`/approvals/${encodeURIComponent(a.key)}`, {
				granted,
				decided_by: "founder",
				notes: "decided from Founder Desk"
			}, `${a.key} ${granted ? "approved" : "rejected"}`);
			setBusy(null);
		};
		const size = compact ? "h-8 px-2.5 text-xs" : "h-10 px-4";
		const spin = (0, import_jsx_runtime.jsx)(LoaderCircle, { className: "animate-spin" });
		const approve = (0, import_jsx_runtime.jsxs)(Button, {
			className: size,
			disabled: !!busy,
			"aria-label": compact ? `Approve ${a.key}` : void 0,
			children: [busy === "approve" ? spin : (0, import_jsx_runtime.jsx)(Check, {}), "Approve"]
		});
		return (0, import_jsx_runtime.jsxs)("span", {
			className: cn("flex gap-2", !compact && "max-sm:[&>*]:flex-1"),
			children: [(0, import_jsx_runtime.jsx)(Confirm, {
				title: `Reject ${a.key}?`,
				description: (0, import_jsx_runtime.jsxs)("p", { children: [a.action, ". Nothing changes; the requester sees it was rejected."] }),
				action: "Reject",
				destructive: true,
				onConfirm: () => void decide(false),
				children: (0, import_jsx_runtime.jsxs)(Button, {
					variant: "outline",
					className: size,
					disabled: !!busy,
					"aria-label": compact ? `Reject ${a.key}` : void 0,
					children: [busy === "reject" ? spin : (0, import_jsx_runtime.jsx)(X, {}), "Reject"]
				})
			}), HIGH_RISK.includes(a.risk) ? (0, import_jsx_runtime.jsx)(HighRiskApprove, {
				a,
				onConfirm: () => void decide(true),
				trigger: approve
			}) : (0, import_jsx_runtime.jsx)(Confirm, {
				title: `Approve ${a.key}?`,
				action: "Approve",
				onConfirm: () => void decide(true),
				description: (0, import_jsx_runtime.jsx)(Facts, { items: [
					["Action", a.action],
					["Risk", a.risk],
					["If approved", a.expected_effect || "Not recorded"],
					["Rollback", a.rollback || "Not recorded"]
				] }),
				children: approve
			})]
		});
	}
	function AgentsSwitch({ className, iconOnPhone }) {
		const d = useData();
		const { act } = useDesk();
		const paused = d.control.agents_paused;
		const [busy, setBusy] = (0, import__desk_react.useState)(false);
		const flip = async () => {
			setBusy(true);
			await act("/control/agents", {
				paused: !paused,
				actor: "founder",
				reason: `${paused ? "resume" : "pause"} from Founder Desk`
			}, `Agents ${paused ? "resumed" : "paused"}`);
			setBusy(false);
		};
		const label = paused ? "Resume agents" : "Pause agents";
		return (0, import_jsx_runtime.jsx)(Confirm, {
			title: `${paused ? "Resume" : "Pause"} autonomous agents?`,
			action: paused ? "Resume agents" : "Pause agents",
			destructive: !paused,
			description: (0, import_jsx_runtime.jsxs)("p", { children: [paused ? "Agents may pick up READY work again. Resuming needs your verified founder sign-in." : "Autonomous execution stops; queued work waits.", " Production services keep running either way."] }),
			onConfirm: () => void flip(),
			children: (0, import_jsx_runtime.jsxs)(Button, {
				variant: paused ? "default" : "outline",
				disabled: busy,
				"aria-label": iconOnPhone ? label : void 0,
				className: cn("h-10", !paused && "text-destructive hover:text-destructive", iconOnPhone && "max-sm:w-10 max-sm:px-0", className),
				children: [busy ? (0, import_jsx_runtime.jsx)(LoaderCircle, { className: "animate-spin" }) : paused ? (0, import_jsx_runtime.jsx)(Play, {}) : (0, import_jsx_runtime.jsx)(Pause, {}), (0, import_jsx_runtime.jsx)("span", {
					className: cn(iconOnPhone && "max-sm:sr-only"),
					children: label
				})]
			})
		}, String(paused));
	}
	function RetryDelivery({ eventId, compact }) {
		const { act } = useDesk();
		const [busy, setBusy] = (0, import__desk_react.useState)(false);
		return (0, import_jsx_runtime.jsx)(Confirm, {
			title: `Retry delivery of event ${eventId}?`,
			action: "Retry delivery",
			description: (0, import_jsx_runtime.jsx)("p", { children: "Telegram may already have received this alert; a retry can send it twice. Check Telegram first, then retry only if it did not arrive." }),
			onConfirm: () => {
				setBusy(true);
				act(`/notifications/${eventId}/retry`, {}, `Delivery of event ${eventId} retried`).finally(() => setBusy(false));
			},
			children: (0, import_jsx_runtime.jsxs)(Button, {
				variant: "outline",
				disabled: busy,
				className: compact ? "h-8 px-2.5 text-xs" : "h-10",
				children: [busy ? (0, import_jsx_runtime.jsx)(LoaderCircle, { className: "animate-spin" }) : (0, import_jsx_runtime.jsx)(RotateCw, {}), "Retry delivery"]
			})
		});
	}
	function ApproveLearning({ id, title, lesson, onDone }) {
		const { act } = useDesk();
		const [busy, setBusy] = (0, import__desk_react.useState)(false);
		return (0, import_jsx_runtime.jsx)(Confirm, {
			title: "Approve this learning?",
			action: "Approve learning",
			description: (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
				(0, import_jsx_runtime.jsx)("p", {
					className: "font-medium text-foreground",
					children: title
				}),
				(0, import_jsx_runtime.jsx)("p", { children: lesson }),
				(0, import_jsx_runtime.jsx)("p", { children: "Agents load approved learnings as instructions." })
			] }),
			onConfirm: () => {
				setBusy(true);
				act(`/learnings/${id}/approve`, {
					actor: "founder",
					reason: "approved from Founder Desk"
				}, "Learning approved").then((ok) => {
					if (ok) onDone();
				}).finally(() => setBusy(false));
			},
			children: (0, import_jsx_runtime.jsxs)(Button, {
				size: "sm",
				disabled: busy,
				className: "w-fit",
				children: [busy ? (0, import_jsx_runtime.jsx)(LoaderCircle, { className: "animate-spin" }) : (0, import_jsx_runtime.jsx)(Check, {}), "Approve"]
			})
		});
	}
	function AuthorizeStageC({ task }) {
		const { act, data } = useDesk();
		const taskKey = task.key;
		const [typed, setTyped] = (0, import__desk_react.useState)("");
		const [minutes, setMinutes] = (0, import__desk_react.useState)(30);
		const [busy, setBusy] = (0, import__desk_react.useState)(false);
		const [shown, setShown] = (0, import__desk_react.useState)(null);
		const live = grantPreview(task, data?.runtime, minutes);
		const p = shown ? {
			...shown,
			problem: live.problem
		} : live;
		const moved = shown !== null && scopeChanged(shown, live);
		const req = confirmedGrantRequest(shown, live, minutes);
		return (0, import_jsx_runtime.jsxs)(AlertDialog, {
			onOpenChange: (open) => {
				setTyped("");
				setShown(open ? grantPreview(task, data?.runtime, minutes) : null);
			},
			children: [(0, import_jsx_runtime.jsx)(AlertDialogTrigger, {
				asChild: true,
				children: (0, import_jsx_runtime.jsxs)(Button, {
					variant: "outline",
					disabled: busy,
					className: "h-9",
					children: [busy ? (0, import_jsx_runtime.jsx)(LoaderCircle, { className: "animate-spin" }) : (0, import_jsx_runtime.jsx)(ShieldCheck, {}), "Authorize Stage C"]
				})
			}), (0, import_jsx_runtime.jsxs)(AlertDialogContent, {
				className: "max-h-[90dvh] overflow-y-auto border-warning/40",
				children: [(0, import_jsx_runtime.jsxs)(AlertDialogHeader, { children: [(0, import_jsx_runtime.jsxs)(AlertDialogTitle, {
					className: "flex items-center gap-2",
					children: [(0, import_jsx_runtime.jsx)(TriangleAlert, { className: "size-4 text-warning" }), "Authorize one autonomous coding attempt"]
				}), (0, import_jsx_runtime.jsx)(AlertDialogDescription, {
					asChild: true,
					children: (0, import_jsx_runtime.jsxs)("div", {
						className: "grid w-full gap-3 text-left text-sm",
						children: [
							(0, import_jsx_runtime.jsxs)("p", { children: [
								"One attempt on ",
								(0, import_jsx_runtime.jsx)("span", {
									className: "font-mono text-foreground",
									children: taskKey
								}),
								", bound to the deployed commit, for at most ",
								minutes,
								" minutes. It enables nothing on its own: the Stage C flag, host acceptance and readiness still decide."
							] }),
							(0, import_jsx_runtime.jsx)(Facts, { items: [
								["Deployed commit", (0, import_jsx_runtime.jsx)("span", {
									className: "break-all font-mono text-xs text-foreground",
									children: p.sha ?? "unknown"
								}, "c")],
								["Files it may change", p.paths ? (0, import_jsx_runtime.jsx)("ul", {
									className: "grid gap-0.5 font-mono text-xs text-foreground",
									children: p.paths.map((f) => (0, import_jsx_runtime.jsx)("li", { children: f }, f))
								}, "f") : "none valid"],
								["Expires", `${minutes} minutes after you confirm (the server starts the clock)`]
							] }),
							p.problem && (0, import_jsx_runtime.jsxs)("p", {
								className: "text-destructive",
								children: [
									"Cannot authorize: ",
									p.problem,
									"."
								]
							}),
							moved && !p.problem && (0, import_jsx_runtime.jsx)("p", {
								className: "text-destructive",
								children: "The task's files or the deployed commit changed since this dialog opened. Close it and open it again to review the new scope."
							}),
							(0, import_jsx_runtime.jsxs)("label", {
								className: "grid gap-1.5 text-muted-foreground",
								children: [(0, import_jsx_runtime.jsx)("span", { children: "Minutes (1–60)" }), (0, import_jsx_runtime.jsx)(Input, {
									type: "number",
									min: 1,
									max: 60,
									value: minutes,
									onChange: (e) => setMinutes(Math.max(1, Math.min(60, Number(e.target.value) || 30))),
									"aria-label": "Minutes"
								})]
							}),
							(0, import_jsx_runtime.jsxs)("label", {
								className: "grid gap-1.5 text-muted-foreground",
								children: [(0, import_jsx_runtime.jsxs)("span", { children: [
									"Type ",
									(0, import_jsx_runtime.jsx)("span", {
										className: "font-mono text-foreground",
										children: taskKey
									}),
									" to authorize"
								] }), (0, import_jsx_runtime.jsx)(Input, {
									value: typed,
									onChange: (e) => setTyped(e.target.value),
									autoComplete: "off",
									spellCheck: false,
									"aria-label": `Type ${taskKey} to authorize`
								})]
							})
						]
					})
				})] }), (0, import_jsx_runtime.jsxs)(AlertDialogFooter, { children: [(0, import_jsx_runtime.jsx)(AlertDialogCancel, { children: "Cancel" }), (0, import_jsx_runtime.jsxs)(AlertDialogAction, {
					disabled: typed.trim() !== taskKey || req === null,
					onClick: () => {
						if (!req) return;
						setBusy(true);
						act("/stage-c/authorization", req, `Stage C authorized for ${taskKey} (${minutes} min)`).finally(() => setBusy(false));
					},
					children: ["Authorize ", taskKey]
				})] })]
			})]
		});
	}
	function AcceptHost({ rt, onDone }) {
		const { act } = useDesk();
		const [busy, setBusy] = (0, import__desk_react.useState)(false);
		const [shown, setShown] = (0, import__desk_react.useState)(null);
		const p = acceptancePreview(rt);
		if (p.problem && shown === null) return null;
		const moved = shown !== null && (p.problem !== null || p.sha !== shown);
		return (0, import_jsx_runtime.jsx)(Confirm, {
			title: "Accept the Stage C host for this commit?",
			action: "Accept host",
			disabled: moved || shown === null,
			onOpenChange: (open) => setShown(open ? p.sha : null),
			description: (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
				(0, import_jsx_runtime.jsx)("p", { children: "Records your acceptance of the host's latest all-PASS check for the deployed commit. The server refuses if that check is missing, stale or for another commit." }),
				(0, import_jsx_runtime.jsx)("p", {
					className: "break-all font-mono text-xs text-foreground",
					children: shown ?? p.sha
				}),
				moved && (0, import_jsx_runtime.jsx)("p", {
					className: "text-destructive",
					children: p.problem ? `Cannot accept: ${p.problem}.` : "The deployed commit changed since this dialog opened. Close it and open it again."
				})
			] }),
			onConfirm: () => {
				if (moved || shown === null) return;
				setBusy(true);
				act("/stage-c/acceptance", { expected_sha: shown }, "Stage C host accepted for the deployed commit").then((ok) => {
					if (ok) onDone();
				}).finally(() => setBusy(false));
			},
			children: (0, import_jsx_runtime.jsxs)(Button, {
				size: "sm",
				variant: "outline",
				disabled: busy,
				className: "h-9 w-fit",
				children: [busy ? (0, import_jsx_runtime.jsx)(LoaderCircle, { className: "animate-spin" }) : (0, import_jsx_runtime.jsx)(ShieldCheck, {}), "Accept host"]
			})
		});
	}
	function RevokeStageC() {
		const { act } = useDesk();
		const [busy, setBusy] = (0, import__desk_react.useState)(false);
		const revoke = async () => {
			setBusy(true);
			const a = await act("/stage-c/authorization/revoke", { reason: "revoked from Founder Desk" }, "One-task Stage C authorization revoked");
			const b = await act("/stage-c/standing/revoke", { reason: "revoked from Founder Desk" }, "Standing Stage C authorization revoked");
			setBusy(false);
			return a && b;
		};
		return (0, import_jsx_runtime.jsx)(Confirm, {
			title: "Revoke all Stage C authority?",
			action: "Revoke",
			destructive: true,
			description: (0, import_jsx_runtime.jsx)("p", { children: "Withdraws the one-task and the standing Stage C authorizations, so no new autonomous coding attempt can start under them." }),
			onConfirm: () => void revoke(),
			children: (0, import_jsx_runtime.jsxs)(Button, {
				variant: "outline",
				disabled: busy,
				className: "h-9 text-destructive hover:text-destructive",
				children: [busy ? (0, import_jsx_runtime.jsx)(LoaderCircle, { className: "animate-spin" }) : (0, import_jsx_runtime.jsx)(ShieldOff, {}), "Revoke Stage C authority"]
			})
		});
	}
	function RevokeStanding({ onDone }) {
		const { act } = useDesk();
		const [busy, setBusy] = (0, import__desk_react.useState)(false);
		return (0, import_jsx_runtime.jsx)(Confirm, {
			title: "Revoke the standing Stage C authorization?",
			action: "Revoke standing authorization",
			destructive: true,
			description: (0, import_jsx_runtime.jsx)("p", { children: "No new autonomous coding attempt can start under the standing grant. A run already in progress is not stopped by this; pause agents for that. Re-issuing is done on the host, not here." }),
			onConfirm: () => {
				setBusy(true);
				act("/stage-c/standing/revoke", { reason: "emergency revoke from Founder Desk" }, standingRevokeMessage).then((ok) => {
					if (ok) onDone();
				}).finally(() => setBusy(false));
			},
			children: (0, import_jsx_runtime.jsxs)(Button, {
				variant: "outline",
				disabled: busy,
				className: "h-11 text-destructive hover:text-destructive",
				children: [busy ? (0, import_jsx_runtime.jsx)(LoaderCircle, { className: "animate-spin" }) : (0, import_jsx_runtime.jsx)(ShieldOff, {}), "Revoke"]
			})
		});
	}
	function MarkReady({ taskKey, status, codeWrite, note }) {
		const { act } = useDesk();
		const [busy, setBusy] = (0, import__desk_react.useState)(false);
		const [refused, setRefused] = (0, import__desk_react.useState)(null);
		return (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [(0, import_jsx_runtime.jsx)(Confirm, {
			title: `Mark ${taskKey} READY?`,
			action: "Mark READY",
			description: (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
				(0, import_jsx_runtime.jsx)(Facts, { items: [
					["Task", (0, import_jsx_runtime.jsx)("span", {
						className: "font-mono",
						children: taskKey
					}, "k")],
					["Now", (0, import_jsx_runtime.jsx)(Status, { value: status }, "s")],
					["After", "READY: the worker may pick it up on its next pass"]
				] }),
				note && (0, import_jsx_runtime.jsx)("p", {
					className: "text-warning",
					children: note
				}),
				codeWrite && (0, import_jsx_runtime.jsx)("p", { children: "This task writes code. The API makes it READY only if agents are running, autonomous code writing is on, the host acceptance and preflight are current for the deployed commit, an unexpired Stage C authorization covers it, and no published pull request owns it. Otherwise it refuses and says why." })
			] }),
			onConfirm: () => {
				setBusy(true);
				setRefused(null);
				act(`/tasks/${encodeURIComponent(taskKey)}/status`, {
					status: "READY",
					actor: "founder",
					reason: "Marked READY from Founder Desk"
				}, `${taskKey} is READY`, setRefused).finally(() => setBusy(false));
			},
			children: (0, import_jsx_runtime.jsxs)(Button, {
				size: "sm",
				className: "h-9",
				disabled: busy,
				children: [busy ? (0, import_jsx_runtime.jsx)(LoaderCircle, { className: "animate-spin" }) : (0, import_jsx_runtime.jsx)(Play, {}), "Mark READY"]
			})
		}), refused && (0, import_jsx_runtime.jsxs)("p", {
			role: "alert",
			className: "order-last basis-full text-[13px] text-destructive [overflow-wrap:anywhere]",
			children: ["Not marked READY: ", refused]
		})] });
	}
	function AnswerMainWatch({ change, base, call }) {
		const { act } = useDesk();
		const [busy, setBusy] = (0, import__desk_react.useState)(false);
		const sha = change?.commit ?? base?.head ?? call?.head ?? "";
		const send = () => {
			setBusy(true);
			(change !== null ? act("/main-watch/acknowledge", change, `Commit ${sha.slice(0, 12)} acknowledged`) : call !== null ? act("/main-watch/call", call, `PR #${call.pr} acknowledged`) : act("/main-watch/baseline", base, `Head ${sha.slice(0, 12)} accepted`)).finally(() => setBusy(false));
		};
		return (0, import_jsx_runtime.jsx)(Confirm, {
			title: change !== null ? "Acknowledge this commit?" : call !== null ? `Acknowledge the outcome of PR #${call.pr}?` : "Accept this head of main?",
			action: base === null ? "Acknowledge" : "Accept head",
			onConfirm: send,
			description: (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [(0, import_jsx_runtime.jsx)("p", { children: change !== null ? "Do this only after you reviewed the commit on GitHub. The warning comes back only if that commit is pushed to main again." : call !== null ? CALL_SEEN[call.outcome] : "Do this only after you reviewed every commit on main since the last checked one. Checks of main go on from this head." }), (0, import_jsx_runtime.jsx)("p", {
				className: "font-mono text-xs break-all text-foreground",
				children: sha
			})] }),
			children: (0, import_jsx_runtime.jsxs)(Button, {
				size: "sm",
				variant: "outline",
				disabled: busy,
				className: "h-8 px-2.5 text-xs",
				children: [busy ? (0, import_jsx_runtime.jsx)(LoaderCircle, { className: "animate-spin" }) : (0, import_jsx_runtime.jsx)(Check, {}), base === null ? "Acknowledge" : "Accept head"]
			})
		});
	}
	// src/lib/delivery.ts
	var DELIVERY_STAGES = [
		["DETECTED", "Detected"],
		["PLANNED", "Planned"],
		["IMPLEMENTING", "Implementing"],
		["TESTING", "Testing"],
		["INDEPENDENT_REVIEW", "Independent review"],
		["PR_OPEN", "PR open"],
		["CI", "CI"],
		["READY_TO_MERGE", "Ready to merge"],
		["MERGED", "Merged"],
		["VERIFYING", "Verifying"],
		["MEASURED", "Measured"]
	];
	function deliveryView(i) {
		const index = DELIVERY_STAGES.findIndex(([k]) => k === i.stage);
		const ci = i.ci_state;
		const evidence = [
			i.pr_number != null ? `PR #${i.pr_number}` : null,
			ci ? `CI ${ci.toLowerCase()}` : null,
			i.failed_check ? `failed: ${i.failed_check}` : null,
			i.repairs ? `${i.repairs} ${i.repairs === "1" ? "repair" : "repairs"}` : null,
			i.review_verdict ? `review ${i.review_verdict.toLowerCase()}` : null
		].filter((x) => !!x);
		const failing = !!i.failed_check || /fail/i.test(ci ?? "");
		const tone = index < 0 ? "warning" : failing ? "danger" : i.stage === "READY_TO_MERGE" ? "warning" : i.stage === "MERGED" || i.stage === "VERIFYING" ? "success" : "info";
		return {
			index: index < 0 ? null : index,
			label: index < 0 ? `Unknown stage ${i.stage}` : DELIVERY_STAGES[index][1],
			tone,
			evidence
		};
	}
	// src/lib/pipeline.ts
	var GITHUB = /^https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/pull\/(\d+)$/;
	var STOPPED = [
		"BLOCKED",
		"WAITING_EXTERNAL",
		"WAITING_APPROVAL"
	];
	var latest = (runs) => [...runs].sort((a, b) => b.id - a.id)[0];
	function mission(t) {
		const imp = t.context?.improvement;
		if (!imp?.stage) return null;
		const history = imp.history ?? [];
		const at = (stage) => [...history].reverse().find((h) => h.stage === stage);
		const current = DELIVERY_STAGES.map(([k]) => k).indexOf(imp.stage);
		const abandoned = imp.stage === "ABANDONED";
		return DELIVERY_STAGES.map(([key, label], i) => {
			const h = at(key);
			const ev = h?.evidence ?? {};
			const url = typeof ev.pr === "string" && GITHUB.test(ev.pr) ? ev.pr : void 0;
			const pr = url ? url.match(GITHUB)[1] : typeof ev.pr === "number" ? ev.pr : typeof ev.pr_number === "number" ? ev.pr_number : null;
			const detail = [
				pr !== null && `PR #${pr}`,
				typeof ev.commit === "string" && ev.commit.slice(0, 7),
				typeof ev.ci_state === "string" && `CI ${ev.ci_state}`,
				typeof ev.failed_check === "string" && `failed: ${ev.failed_check}`,
				typeof ev.verdict === "string" && `review ${ev.verdict.toLowerCase()}`
			].filter(Boolean).join(" · ") || void 0;
			return {
				key,
				label,
				state: abandoned ? h ? "done" : "cancelled" : i < current ? h ? "done" : "pending" : i === current ? t.status === "BLOCKED" ? "blocked" : t.status === "FAILED" ? "failed" : "current" : "pending",
				at: h?.at ?? null,
				detail,
				href: url
			};
		});
	}
	function taskPipeline(t) {
		const m = mission(t);
		if (m) return m;
		const run = t.runs.length ? latest(t.runs) : void 0;
		const s = t.status;
		const closed = s === "DONE" || s === "CANCELLED";
		const created = {
			key: "created",
			label: "Created",
			state: "done",
			at: t.created_at,
			detail: t.origin ? `${t.origin.automatic ? "automatically by" : "by"} ${t.origin.by}` : void 0
		};
		const queued = {
			key: "queued",
			label: "Queued for an agent",
			at: null,
			state: ["READY", "QUEUED"].includes(s) ? "waiting" : s === "BACKLOG" || s === "IDEA" ? "pending" : run || t.started_at ? "done" : "pending",
			detail: s === "BACKLOG" ? "In the backlog: not released to the worker" : t.assigned_agent ? `for ${t.assigned_agent}` : "no agent assigned"
		};
		const attempts = t.runs.length;
		const runStep = !run ? {
			key: "run",
			label: "Agent run",
			state: s === "IN_PROGRESS" ? "current" : "pending",
			at: t.started_at,
			detail: s === "IN_PROGRESS" ? "Claimed; the run has not been recorded yet" : void 0
		} : {
			key: "run",
			label: attempts > 1 ? `Agent run · attempt ${attempts}` : "Agent run",
			at: run.started_at,
			until: run.ended_at,
			state: run.status === "STARTED" ? "current" : run.status === "SUCCEEDED" ? "done" : run.status === "ESCALATED" ? "blocked" : "failed",
			detail: [run.provider, run.status === "STARTED" ? "running" : run.error].filter(Boolean).join(" · ") || void 0
		};
		const verdict = run?.supervisor_verdict;
		const steps = [
			created,
			queued,
			runStep,
			{
				key: "check",
				label: "Supervisor check",
				at: verdict ? run?.ended_at : null,
				state: !verdict ? "pending" : verdict === "APPROVED" ? "done" : verdict === "ESCALATED" ? "blocked" : "failed",
				detail: verdict ? [verdict.toLowerCase().replaceAll("_", " "), run?.supervisor_notes].filter(Boolean).join(" · ") : void 0
			},
			{
				key: "review",
				label: "Founder review",
				at: null,
				state: s === "REVIEW" ? "waiting" : s === "DONE" ? "done" : s === "CANCELLED" ? "cancelled" : "pending",
				detail: s === "REVIEW" ? "Finished by the agent; not done until you accept it" : void 0
			},
			{
				key: "done",
				label: s === "CANCELLED" ? "Cancelled" : "Done",
				at: closed ? t.completed_at : null,
				state: s === "DONE" ? "done" : s === "CANCELLED" ? "cancelled" : "pending"
			}
		];
		if (STOPPED.includes(s) || s === "FAILED") {
			const i = steps.findIndex((x) => x.state !== "done");
			if (i >= 0 && steps[i].state !== "failed") steps[i] = {
				...steps[i],
				state: s === "FAILED" ? "failed" : "blocked",
				detail: [s === "WAITING_APPROVAL" ? "Waiting for your approval" : s === "WAITING_EXTERNAL" ? "Waiting on something outside the company" : null, t.error].filter(Boolean).join(" · ") || steps[i].detail
			};
		}
		return steps;
	}
	// src/lib/deliverable.ts
	function deliverableItems(artifacts) {
		if (!artifacts || typeof artifacts !== "object" || Array.isArray(artifacts)) return [];
		const items = artifacts.actions;
		return Array.isArray(items) ? items.filter((x) => typeof x === "string" && x.trim().length > 0).slice(0, 50) : [];
	}
	// src/components/ui/dialog.tsx
	function Dialog({ ...props }) {
		return (0, import_jsx_runtime.jsx)(Dialog$1.Root, {
			"data-slot": "dialog",
			...props
		});
	}
	function DialogPortal({ ...props }) {
		return (0, import_jsx_runtime.jsx)(Dialog$1.Portal, {
			"data-slot": "dialog-portal",
			...props
		});
	}
	function DialogOverlay({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)(Dialog$1.Overlay, {
			"data-slot": "dialog-overlay",
			className: cn("fixed inset-0 isolate z-50 bg-black/20 duration-150 dark:bg-black/50 supports-backdrop-filter:backdrop-blur-xs data-open:animate-in data-open:fade-in-0 data-closed:animate-out data-closed:fade-out-0", className),
			...props
		});
	}
	function DialogContent({ className, children, showCloseButton = true, ...props }) {
		return (0, import_jsx_runtime.jsxs)(DialogPortal, { children: [(0, import_jsx_runtime.jsx)(DialogOverlay, {}), (0, import_jsx_runtime.jsxs)(Dialog$1.Content, {
			"data-slot": "dialog-content",
			className: cn("fixed top-1/2 left-1/2 z-50 grid w-full max-w-[calc(100%-2rem)] -translate-x-1/2 -translate-y-1/2 gap-4 rounded-xl bg-popover p-5 text-sm text-popover-foreground shadow-float ring-1 ring-foreground/10 duration-150 outline-none sm:max-w-sm data-open:animate-in data-open:fade-in-0 data-open:zoom-in-95 data-closed:animate-out data-closed:fade-out-0 data-closed:zoom-out-95", className),
			...props,
			children: [children, showCloseButton && (0, import_jsx_runtime.jsx)(Dialog$1.Close, {
				"data-slot": "dialog-close",
				asChild: true,
				children: (0, import_jsx_runtime.jsxs)(Button, {
					variant: "ghost",
					className: "absolute top-2 right-2",
					size: "icon-sm",
					children: [(0, import_jsx_runtime.jsx)(X, {}), (0, import_jsx_runtime.jsx)("span", {
						className: "sr-only",
						children: "Close"
					})]
				})
			})]
		})] });
	}
	function DialogHeader({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)("div", {
			"data-slot": "dialog-header",
			className: cn("flex flex-col gap-2", className),
			...props
		});
	}
	function DialogFooter({ className, showCloseButton = false, children, ...props }) {
		return (0, import_jsx_runtime.jsxs)("div", {
			"data-slot": "dialog-footer",
			className: cn("-mx-4 -mb-4 flex flex-col-reverse gap-2 rounded-b-xl border-t bg-muted/50 p-4 sm:flex-row sm:justify-end", className),
			...props,
			children: [children, showCloseButton && (0, import_jsx_runtime.jsx)(Dialog$1.Close, {
				asChild: true,
				children: (0, import_jsx_runtime.jsx)(Button, {
					variant: "outline",
					children: "Close"
				})
			})]
		});
	}
	function DialogTitle({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)(Dialog$1.Title, {
			"data-slot": "dialog-title",
			className: cn("font-heading text-base leading-none font-medium", className),
			...props
		});
	}
	function DialogDescription({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)(Dialog$1.Description, {
			"data-slot": "dialog-description",
			className: cn("text-sm text-muted-foreground *:[a]:underline *:[a]:underline-offset-3 *:[a]:hover:text-foreground", className),
			...props
		});
	}
	// src/components/detail.tsx
	function Confirm({ title, description, action, destructive, onConfirm, children, disabled, onOpenChange }) {
		return (0, import_jsx_runtime.jsxs)(AlertDialog, {
			onOpenChange,
			children: [(0, import_jsx_runtime.jsx)(AlertDialogTrigger, {
				asChild: true,
				children
			}), (0, import_jsx_runtime.jsxs)(AlertDialogContent, { children: [(0, import_jsx_runtime.jsxs)(AlertDialogHeader, { children: [(0, import_jsx_runtime.jsx)(AlertDialogTitle, { children: title }), (0, import_jsx_runtime.jsx)(AlertDialogDescription, {
				asChild: true,
				children: (0, import_jsx_runtime.jsx)("div", {
					className: "grid gap-2 text-sm",
					children: description
				})
			})] }), (0, import_jsx_runtime.jsxs)(AlertDialogFooter, { children: [(0, import_jsx_runtime.jsx)(AlertDialogCancel, {
				className: "h-11",
				children: "Cancel"
			}), (0, import_jsx_runtime.jsx)(AlertDialogAction, {
				className: "h-11",
				variant: destructive ? "destructive" : "default",
				disabled,
				onClick: onConfirm,
				children: action
			})] })] })]
		});
	}
	function InfoDialog({ title, open, onOpenChange, children, description }) {
		return (0, import_jsx_runtime.jsx)(Dialog, {
			open,
			onOpenChange,
			children: (0, import_jsx_runtime.jsxs)(DialogContent, {
				className: "max-h-[85vh] overflow-y-auto sm:max-w-2xl",
				children: [(0, import_jsx_runtime.jsxs)(DialogHeader, { children: [(0, import_jsx_runtime.jsx)(DialogTitle, { children: title }), description && (0, import_jsx_runtime.jsx)(DialogDescription, { children: description })] }), children]
			})
		});
	}
	var Pre = ({ children }) => (0, import_jsx_runtime.jsx)("pre", {
		className: "max-h-96 overflow-auto rounded-lg bg-muted p-3 font-mono text-xs leading-relaxed whitespace-pre-wrap [overflow-wrap:anywhere]",
		children
	});
	var Section = ({ title, children }) => (0, import_jsx_runtime.jsxs)("section", {
		className: "grid min-w-0 grid-cols-1 gap-2",
		children: [(0, import_jsx_runtime.jsx)("h3", {
			className: "text-xs font-medium text-muted-foreground",
			children: title
		}), children]
	});
	var Text = ({ text, none }) => text ? (0, import_jsx_runtime.jsx)("p", {
		className: "text-sm leading-relaxed whitespace-pre-wrap",
		children: text
	}) : (0, import_jsx_runtime.jsx)("p", {
		className: "text-sm text-muted-foreground",
		children: none
	});
	var Chips = ({ items }) => {
		const list = (Array.isArray(items) ? items : items ? String(items).split(/[,\s]+/) : []).filter(Boolean);
		return list.length ? (0, import_jsx_runtime.jsx)("div", {
			className: "flex flex-wrap gap-1.5",
			children: list.map((x) => (0, import_jsx_runtime.jsx)(Tag, { children: x }, x))
		}) : (0, import_jsx_runtime.jsx)(Muted, { children: "None" });
	};
	function Advanced({ children }) {
		return (0, import_jsx_runtime.jsxs)(Collapsible, {
			className: "rounded-lg border bg-surface/50",
			children: [(0, import_jsx_runtime.jsxs)(CollapsibleTrigger, {
				className: "group flex w-full items-center gap-2 px-3 py-2 text-sm text-muted-foreground hover:text-foreground",
				children: [(0, import_jsx_runtime.jsx)(ChevronRight, { className: "size-4 transition-transform group-data-[state=open]:rotate-90" }), "Advanced · raw data"]
			}), (0, import_jsx_runtime.jsx)(CollapsibleContent, {
				className: "grid gap-4 border-t p-3",
				children
			})]
		});
	}
	function Runs({ runs }) {
		const { open } = useDesk();
		if (!runs.length) return (0, import_jsx_runtime.jsx)(Muted, { children: "No runs recorded. The worker has not executed this yet." });
		return (0, import_jsx_runtime.jsx)("div", {
			className: "grid gap-2",
			children: runs.map((r) => (0, import_jsx_runtime.jsxs)("div", {
				className: "grid gap-1 rounded-lg border p-2.5 text-sm",
				children: [
					(0, import_jsx_runtime.jsxs)("div", {
						className: "flex flex-wrap items-center gap-2",
						children: [
							(0, import_jsx_runtime.jsx)(Status, { value: r.status }),
							(0, import_jsx_runtime.jsx)("span", {
								className: "font-mono text-xs",
								children: r.provider ?? "—"
							}),
							(0, import_jsx_runtime.jsx)(Muted, { children: when(r.started_at) }),
							(0, import_jsx_runtime.jsx)("span", {
								className: "font-mono text-xs text-muted-foreground",
								children: duration(r.started_at, r.ended_at)
							}),
							r.task && (0, import_jsx_runtime.jsx)("button", {
								className: "ml-auto",
								onClick: () => open({
									kind: "task",
									key: r.task
								}),
								children: (0, import_jsx_runtime.jsx)(TaskKey, { k: r.task })
							})
						]
					}),
					r.supervisor_verdict && (0, import_jsx_runtime.jsxs)("div", {
						className: "text-xs text-muted-foreground",
						children: [
							"Supervisor ",
							(0, import_jsx_runtime.jsx)("b", {
								className: "text-foreground",
								children: r.supervisor_verdict
							}),
							r.supervisor_notes && ` · ${r.supervisor_notes}`
						]
					}),
					r.error && (0, import_jsx_runtime.jsx)("div", {
						className: "text-xs text-destructive",
						children: r.error
					})
				]
			}, r.id))
		});
	}
	function StandsNow({ t }) {
		const { data, act, open, go, compose } = useDesk();
		const s = story(t, { paused: data?.control.agents_paused });
		const [agent, setAgent] = (0, import__desk_react.useState)(t.assigned_agent ?? "");
		const agents = (data?.agents ?? []).filter((a) => a.enabled !== false);
		return (0, import_jsx_runtime.jsxs)("section", {
			"aria-label": "Where this task stands",
			className: "grid gap-4 rounded-xl border bg-surface/60 p-4",
			children: [
				(0, import_jsx_runtime.jsxs)("div", {
					className: "flex flex-wrap items-center gap-x-3 gap-y-1.5",
					children: [(0, import_jsx_runtime.jsx)(Status, {
						value: t.status,
						pill: true,
						tone: s.tone
					}), (0, import_jsx_runtime.jsx)("span", {
						className: "text-sm font-medium",
						children: s.now
					})]
				}),
				s.blocker && (0, import_jsx_runtime.jsxs)("div", {
					className: cn("grid gap-1 rounded-lg border-l-2 py-1.5 pl-3 text-sm", s.tone === "danger" ? "border-destructive" : "border-warning"),
					children: [
						(0, import_jsx_runtime.jsx)("span", {
							className: "text-xs font-medium text-muted-foreground",
							children: ["BLOCKED", "FAILED"].includes(t.status) ? "Why it stopped" : "Waiting on"
						}),
						(0, import_jsx_runtime.jsx)("span", {
							className: "[overflow-wrap:anywhere]",
							children: s.blocker === "unrecorded" ? (0, import_jsx_runtime.jsx)(Muted, { children: "No reason was recorded. The run history below is the only evidence." }) : s.blocker
						}),
						s.waitingOn.length > 0 && (0, import_jsx_runtime.jsx)("span", {
							className: "flex flex-wrap gap-1.5 pt-0.5",
							children: s.waitingOn.map((d) => (0, import_jsx_runtime.jsxs)("button", {
								onClick: () => open({
									kind: "task",
									key: d.key
								}),
								className: "rounded-md border bg-background px-1.5 py-0.5 font-mono text-[11px] hover:bg-muted",
								children: [
									d.key,
									" · ",
									humanize(d.status).toLowerCase()
								]
							}, d.key))
						})
					]
				}),
				(0, import_jsx_runtime.jsxs)("p", {
					className: "text-[13px] text-muted-foreground",
					children: [(0, import_jsx_runtime.jsx)("span", {
						className: "font-medium text-foreground",
						children: "Next: "
					}), s.next]
				}),
				(0, import_jsx_runtime.jsx)(Pipeline$1, { t }),
				(s.founder.length > 0 || canOfferReady(t) || isCodeWrite(t)) && (0, import_jsx_runtime.jsxs)("div", {
					className: "grid gap-2 border-t border-border/70 pt-3",
					children: [
						(0, import_jsx_runtime.jsx)("span", {
							className: "text-xs font-medium text-muted-foreground",
							children: "What you can do"
						}),
						(0, import_jsx_runtime.jsxs)("div", {
							className: "flex flex-wrap items-center gap-2",
							children: [
								s.founder.includes("approve") && (0, import_jsx_runtime.jsx)(Button, {
									size: "sm",
									className: "h-9",
									onClick: () => {
										open(null);
										go("approvals");
									},
									children: "Decide in Approvals"
								}),
								s.founder.includes("assign") && (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [(0, import_jsx_runtime.jsxs)(Select, {
									value: agent,
									onValueChange: setAgent,
									children: [(0, import_jsx_runtime.jsx)(SelectTrigger, {
										className: "h-9 w-48",
										"aria-label": "Agent to assign",
										children: (0, import_jsx_runtime.jsx)(SelectValue, { placeholder: "Choose agent" })
									}), (0, import_jsx_runtime.jsx)(SelectContent, { children: agents.map((a) => (0, import_jsx_runtime.jsx)(SelectItem, {
										value: a.key,
										children: a.name
									}, a.key)) })]
								}), (0, import_jsx_runtime.jsx)(Button, {
									size: "sm",
									variant: "outline",
									className: "h-9",
									disabled: !agent || agent === t.assigned_agent,
									onClick: async () => {
										if (await act(`/tasks/${encodeURIComponent(t.key)}/assign`, {
											agent,
											actor: "founder"
										}, `${t.key} assigned to ${agent}`)) open(null);
									},
									children: t.assigned_agent ? "Reassign" : "Assign"
								})] }),
								canOfferReady(t) && (0, import_jsx_runtime.jsx)(MarkReady, {
									taskKey: t.key,
									status: t.status,
									codeWrite: isCodeWrite(t),
									note: readyNote(t)
								}),
								s.founder.includes("follow-up") && (0, import_jsx_runtime.jsx)(Button, {
									size: "sm",
									variant: "outline",
									className: "h-9",
									onClick: () => {
										open(null);
										compose(true);
									},
									children: "New follow-up task"
								}),
								t.context?.write === true && !["DONE", "CANCELLED"].includes(t.status) && (0, import_jsx_runtime.jsx)(AuthorizeStageC, { task: t })
							]
						}),
						(0, import_jsx_runtime.jsx)("p", {
							className: "text-[11px] text-muted-foreground",
							children: "Closing or cancelling a task is not available in the Desk yet."
						})
					]
				})
			]
		});
	}
	function TaskBody({ t }) {
		const { data, go, open } = useDesk();
		const deliverable = deliverableItems(t.artifacts);
		const unit = data?.portfolio?.find((u) => u.key === t.business_unit);
		return (0, import_jsx_runtime.jsxs)("div", {
			className: "grid min-w-0 grid-cols-1 gap-6",
			children: [
				(0, import_jsx_runtime.jsx)(StandsNow, { t }),
				(0, import_jsx_runtime.jsx)(MergePanel, {
					taskKey: t.key,
					status: t.status,
					context: t.context
				}),
				(0, import_jsx_runtime.jsxs)("div", {
					className: "flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-muted-foreground",
					children: [
						(0, import_jsx_runtime.jsx)(Tag, {
							tone: priorityTone(t.priority),
							children: t.priority
						}),
						(0, import_jsx_runtime.jsxs)("span", { children: [t.risk.toLowerCase(), " risk"] }),
						t.business_unit && (unit ? (0, import_jsx_runtime.jsxs)("button", {
							type: "button",
							className: "inline-flex min-h-7 items-center gap-1 font-medium text-foreground underline-offset-2 hover:underline",
							onClick: () => {
								open(null);
								go("project", unit.key);
							},
							children: [
								"· ",
								unit.name,
								t.project && ` / ${t.project}`,
								(0, import_jsx_runtime.jsx)(ChevronRight, { className: "size-3.5" })
							]
						}) : (0, import_jsx_runtime.jsxs)("span", { children: [
							"· ",
							t.business_unit,
							t.project && ` / ${t.project}`
						] })),
						(0, import_jsx_runtime.jsxs)("span", { children: ["· ", t.assigned_agent ? (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: ["owned by ", (0, import_jsx_runtime.jsx)("b", {
							className: "font-medium text-foreground",
							children: t.assigned_agent
						})] }) : "unassigned"] }),
						t.approval_required && (0, import_jsx_runtime.jsx)(Status, {
							value: "NEEDS_APPROVAL",
							label: "Founder approval required"
						})
					]
				}),
				t.origin && (0, import_jsx_runtime.jsxs)(Section, {
					title: "Why this task exists",
					children: [
						(0, import_jsx_runtime.jsxs)("p", {
							className: "text-sm",
							children: [t.origin.automatic ? (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: ["Opened automatically by ", (0, import_jsx_runtime.jsx)("b", {
								className: "font-medium",
								children: t.origin.by
							})] }) : (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: ["Requested by ", (0, import_jsx_runtime.jsx)("b", {
								className: "font-medium",
								children: t.origin.by
							})] }), t.origin.trigger && (0, import_jsx_runtime.jsxs)(Muted, { children: [" · ", t.origin.trigger] })]
						}),
						t.origin.reason && t.origin.reason !== t.origin.trigger && (0, import_jsx_runtime.jsx)(Muted, {
							className: "text-xs",
							children: t.origin.reason
						}),
						t.goal && (0, import_jsx_runtime.jsxs)("p", {
							className: "text-xs",
							children: [
								(0, import_jsx_runtime.jsx)(Muted, { children: "Serves goal " }),
								t.goal.title,
								t.goal.status && (0, import_jsx_runtime.jsxs)(Muted, { children: [" · ", t.goal.status.toLowerCase()] })
							]
						})
					]
				}),
				(0, import_jsx_runtime.jsx)(Section, {
					title: "Objective",
					children: (0, import_jsx_runtime.jsx)(Text, {
						text: t.objective,
						none: "No objective recorded."
					})
				}),
				(0, import_jsx_runtime.jsx)(Section, {
					title: "Done when",
					children: (0, import_jsx_runtime.jsx)(Text, {
						text: t.success_criteria,
						none: "No success criteria recorded."
					})
				}),
				!t.origin?.automatic && t.description && t.description !== t.title && t.description !== t.objective && (0, import_jsx_runtime.jsx)(Section, {
					title: "Request",
					children: (0, import_jsx_runtime.jsx)(Text, {
						text: t.description,
						none: ""
					})
				}),
				deliverable.length > 0 && (0, import_jsx_runtime.jsx)(Section, {
					title: "Deliverable",
					children: (0, import_jsx_runtime.jsx)("ol", {
						className: "grid list-decimal gap-2 pl-5 text-sm leading-relaxed [overflow-wrap:anywhere]",
						children: deliverable.map((x, i) => (0, import_jsx_runtime.jsx)("li", {
							className: "whitespace-pre-wrap",
							children: x
						}, i))
					})
				}),
				(0, import_jsx_runtime.jsxs)(Section, {
					title: "Result",
					children: [t.error && !["BLOCKED", "FAILED"].includes(t.status) ? (0, import_jsx_runtime.jsx)("p", {
						className: "text-sm text-destructive [overflow-wrap:anywhere]",
						children: t.error
					}) : (0, import_jsx_runtime.jsx)(Text, {
						text: t.result,
						none: "No result recorded yet."
					}), t.supervisor && (0, import_jsx_runtime.jsxs)("p", {
						className: "mt-1 text-sm",
						children: [
							(0, import_jsx_runtime.jsx)(Muted, { children: "Supervisor verdict: " }),
							(0, import_jsx_runtime.jsx)(Status, { value: t.supervisor.verdict }),
							t.supervisor.notes && (0, import_jsx_runtime.jsxs)(Muted, { children: [" · ", t.supervisor.notes] })
						]
					})]
				}),
				t.dependencies.length > 0 && (0, import_jsx_runtime.jsx)(Section, {
					title: "Depends on",
					children: (0, import_jsx_runtime.jsx)(Chips, { items: t.dependencies.map((d) => `${d.key} · ${d.status}`) })
				}),
				(0, import_jsx_runtime.jsx)(Section, {
					title: "Runs",
					children: (0, import_jsx_runtime.jsx)(Runs, { runs: t.runs })
				}),
				(0, import_jsx_runtime.jsxs)(Advanced, { children: [(0, import_jsx_runtime.jsx)(Section, {
					title: "Context",
					children: t.context ? (0, import_jsx_runtime.jsx)(Pre, { children: JSON.stringify(t.context, null, 2) }) : (0, import_jsx_runtime.jsx)(Muted, { children: "None" })
				}), (0, import_jsx_runtime.jsx)(Section, {
					title: "Artifacts",
					children: t.artifacts ? (0, import_jsx_runtime.jsx)(Pre, { children: JSON.stringify(t.artifacts, null, 2) }) : (0, import_jsx_runtime.jsx)(Muted, { children: "None" })
				})] })
			]
		});
	}
	function waitReason(reason) {
		if (reason === null) return "Eligible for unattended work";
		return {
			not_opted_in: "Not enabled for unattended work",
			needs_human_gate: "Requires human review / approval",
			waiting_external: "Waiting for external evidence",
			awaiting_review: "Waiting for result review",
			awaiting_ready: "Queued; waiting for READY admission",
			approval_required: "Waiting for approval",
			agents_paused: "Automation is paused",
			agent_disabled: "Agent is disabled",
			blocked: "Task is blocked",
			running: "Task is running",
			daily_run_budget: "Daily run budget reached",
			code_write_disabled: "Repository writes are disabled",
			stage_c_not_implemented: "Stage C execution is unavailable"
		}[reason] ?? reason.replaceAll("_", " ");
	}
	function AgentBody({ a }) {
		const { open } = useDesk();
		const [work, setWork] = (0, import__desk_react.useState)(null);
		const runOnce = async () => {
			const out = await api("/dispatch/run", {});
			setWork(out.paused ? "paused" : out.work.filter((w) => w.agent === a.key).map((w) => w.next_command));
		};
		return (0, import_jsx_runtime.jsxs)("div", {
			className: "grid min-w-0 grid-cols-1 gap-5",
			children: [
				(0, import_jsx_runtime.jsxs)("div", {
					className: "flex flex-wrap items-center gap-2",
					children: [(0, import_jsx_runtime.jsx)(Status, { value: a.status }), (0, import_jsx_runtime.jsx)(Muted, { children: a.role })]
				}),
				(0, import_jsx_runtime.jsxs)(Section, {
					title: "Unattended task eligibility",
					children: [a.unattended_tasks === void 0 ? (0, import_jsx_runtime.jsx)(Muted, { children: "No verified eligibility data from this API." }) : a.unattended_tasks.length ? (0, import_jsx_runtime.jsx)("div", {
						className: "grid grid-cols-1 gap-2",
						children: a.unattended_tasks.map((t) => (0, import_jsx_runtime.jsxs)("button", {
							onClick: () => open({
								kind: "task",
								key: t.task
							}),
							className: "rounded-lg border px-3 py-2 text-left text-sm hover:bg-muted",
							children: [
								(0, import_jsx_runtime.jsx)(TaskKey, { k: t.task }),
								" · ",
								waitReason(t.reason),
								t.approval_required && (0, import_jsx_runtime.jsx)("p", {
									className: "text-xs text-muted-foreground",
									children: "Founder approval required."
								})
							]
						}, t.task))
					}) : (0, import_jsx_runtime.jsx)(Muted, { children: "No open tasks in the recent task window." }), (0, import_jsx_runtime.jsx)("p", {
						className: "mt-2 text-xs text-muted-foreground",
						children: "Task eligibility is separate from provider capacity. No model is called by this view."
					})]
				}),
				(0, import_jsx_runtime.jsx)("div", { children: (0, import_jsx_runtime.jsxs)(Button, {
					size: "sm",
					onClick: runOnce,
					children: [(0, import_jsx_runtime.jsx)(Play, {}), "Check attended task plans"]
				}) }),
				work !== null && (work === "paused" ? (0, import_jsx_runtime.jsx)(Muted, { children: "Agent execution is paused. No models were called." }) : work.length ? (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [(0, import_jsx_runtime.jsxs)("p", {
					className: "text-sm",
					children: [(0, import_jsx_runtime.jsx)("b", { children: work.length }), " attended task plan(s). Run on the laptop; approval gates still apply:"]
				}), (0, import_jsx_runtime.jsx)(Pre, { children: work.join("\n") })] }) : (0, import_jsx_runtime.jsxs)(Muted, { children: [
					"No work for ",
					a.key,
					". It stays asleep; no model was called."
				] })),
				(0, import_jsx_runtime.jsx)(Section, {
					title: "Now",
					children: (0, import_jsx_runtime.jsx)(Facts, { items: [
						["Current task", a.current_task && `${a.current_task.key} · ${a.current_task.title}`],
						["Last run", a.last_run && when(a.last_run)],
						["Last success", a.last_success && when(a.last_success)],
						["Cost today", usd(a.cost_today_usd)]
					] })
				}),
				a.last_error && (0, import_jsx_runtime.jsxs)(Section, {
					title: "Last recorded failure",
					children: [(0, import_jsx_runtime.jsx)("p", {
						className: "text-sm",
						children: a.last_error
					}), (0, import_jsx_runtime.jsx)(Muted, { children: "Historical information; current task eligibility is shown above." })]
				}),
				(0, import_jsx_runtime.jsx)(Section, {
					title: "Recent work",
					children: a.recent_tasks.length ? (0, import_jsx_runtime.jsx)("div", {
						className: "grid grid-cols-1 gap-1.5",
						children: a.recent_tasks.map((t) => (0, import_jsx_runtime.jsxs)("button", {
							onClick: () => open({
								kind: "task",
								key: t.key
							}),
							className: "flex items-center gap-2 rounded-lg border px-2.5 py-2 text-left text-sm hover:bg-muted",
							children: [
								(0, import_jsx_runtime.jsx)(TaskKey, { k: t.key }),
								(0, import_jsx_runtime.jsx)("span", {
									className: "min-w-0 flex-1 truncate",
									children: t.title
								}),
								(0, import_jsx_runtime.jsx)(Status, { value: t.status })
							]
						}, t.key))
					}) : (0, import_jsx_runtime.jsx)(Muted, { children: "No task history." })
				}),
				(0, import_jsx_runtime.jsx)(Section, {
					title: "Run history",
					children: (0, import_jsx_runtime.jsx)(Runs, { runs: a.recent_runs ?? [] })
				}),
				(0, import_jsx_runtime.jsx)(Section, {
					title: "Learnings",
					children: a.recent_learnings.length ? a.recent_learnings.map((l) => (0, import_jsx_runtime.jsxs)("p", {
						className: "text-sm",
						children: [
							(0, import_jsx_runtime.jsx)("b", { children: l.title }),
							(0, import_jsx_runtime.jsx)("br", {}),
							(0, import_jsx_runtime.jsx)(Muted, { children: l.lesson })
						]
					}, l.title)) : (0, import_jsx_runtime.jsx)(Muted, { children: "No related learnings." })
				}),
				(0, import_jsx_runtime.jsx)(Section, {
					title: "Notebook",
					children: a.notebook.length ? a.notebook.map((n) => (0, import_jsx_runtime.jsxs)("div", {
						className: "flex gap-2 text-sm",
						children: [
							(0, import_jsx_runtime.jsxs)(Tag, { children: ["×", n.refs] }),
							(0, import_jsx_runtime.jsx)("span", {
								className: "min-w-0 flex-1 [overflow-wrap:anywhere]",
								children: n.note
							}),
							(0, import_jsx_runtime.jsx)(Muted, {
								className: "shrink-0",
								children: ago(n.last_seen_at)
							})
						]
					}, n.note)) : (0, import_jsx_runtime.jsx)(Muted, { children: "No notebook entries." })
				}),
				(0, import_jsx_runtime.jsxs)(Advanced, { children: [
					(0, import_jsx_runtime.jsxs)(Section, {
						title: "Identity",
						children: [(0, import_jsx_runtime.jsx)("p", {
							className: "text-sm",
							children: a.identity.description
						}), (0, import_jsx_runtime.jsx)(Chips, { items: a.identity.capabilities })]
					}),
					(0, import_jsx_runtime.jsx)(Section, {
						title: "Skills",
						children: (0, import_jsx_runtime.jsx)(Chips, { items: a.identity.skills })
					}),
					(0, import_jsx_runtime.jsx)(Section, {
						title: "Allowed tools",
						children: (0, import_jsx_runtime.jsx)(Chips, { items: a.identity.allowed_tools })
					}),
					(0, import_jsx_runtime.jsx)(Section, {
						title: "Triggers",
						children: (0, import_jsx_runtime.jsx)(Chips, { items: a.triggers.map((x) => x.type + (x.event_type ? `: ${x.event_type}` : "")) })
					}),
					(0, import_jsx_runtime.jsx)(Section, {
						title: "Schedule",
						children: a.schedule ? (0, import_jsx_runtime.jsx)(Pre, { children: JSON.stringify(a.schedule, null, 2) }) : (0, import_jsx_runtime.jsx)(Muted, { children: "No automatic schedule" })
					}),
					(0, import_jsx_runtime.jsx)(Section, {
						title: "Memory policy",
						children: (0, import_jsx_runtime.jsx)(Pre, { children: JSON.stringify(a.memory_policy, null, 2) })
					})
				] })
			]
		});
	}
	function CopyKey({ value }) {
		const [done, setDone] = (0, import__desk_react.useState)(false);
		return (0, import_jsx_runtime.jsx)("button", {
			"aria-label": `Copy ${value}`,
			title: "Copy key",
			className: "grid size-5 place-items-center rounded text-muted-foreground transition-colors hover:bg-muted hover:text-foreground",
			onClick: () => navigator.clipboard.writeText(value).then(() => {
				setDone(true);
				setTimeout(() => setDone(false), 1200);
			}, () => toast.error("Copy failed")),
			children: done ? (0, import_jsx_runtime.jsx)(Check, { className: "size-3" }) : (0, import_jsx_runtime.jsx)(Copy, { className: "size-3" })
		});
	}
	function useNarrow() {
		const query = "(max-width: 639px)";
		const [narrow, setNarrow] = (0, import__desk_react.useState)(() => typeof matchMedia === "function" && matchMedia(query).matches);
		(0, import__desk_react.useEffect)(() => {
			const m = matchMedia(query);
			const on = () => setNarrow(m.matches);
			m.addEventListener("change", on);
			return () => m.removeEventListener("change", on);
		}, []);
		return narrow;
	}
	function DetailSheet() {
		const { detail, open, lastOk } = useDesk();
		const narrow = useNarrow();
		const [body, setBody] = (0, import__desk_react.useState)(null);
		const [error, setError] = (0, import__desk_react.useState)(null);
		const [attempt, setAttempt] = (0, import__desk_react.useState)(0);
		const returnFocus = useReturnFocus();
		(0, import__desk_react.useEffect)(() => {
			if (!detail) return;
			let live = true;
			setBody(null);
			setError(null);
			const { kind, key } = detail;
			api(`/${kind === "task" ? "tasks" : "agents"}/${encodeURIComponent(key)}`).then((v) => live && setBody(kind === "task" ? {
				kind,
				v: checkTaskDetail(v, key)
			} : {
				kind,
				v: checkAgentDetail(v, key)
			})).catch((e) => live && setError(e.message));
			return () => {
				live = false;
			};
		}, [detail, attempt]);
		(0, import__desk_react.useEffect)(() => {
			if (!detail || !lastOk) return;
			let live = true;
			const { kind, key } = detail;
			api(`/${kind === "task" ? "tasks" : "agents"}/${encodeURIComponent(key)}`).then((v) => live && setBody((b) => b && b.v.key === key ? kind === "task" ? {
				kind,
				v: checkTaskDetail(v, key)
			} : {
				kind,
				v: checkAgentDetail(v, key)
			} : b)).catch(() => {});
			return () => {
				live = false;
			};
		}, [lastOk]);
		const key = body?.kind === "task" ? body.v.key : body ? body.v.key : detail?.key;
		const title = !body ? "Loading…" : body.kind === "task" ? body.v.title : body.v.name;
		return (0, import_jsx_runtime.jsx)(Sheet, {
			open: !!detail,
			onOpenChange: (o) => !o && open(null),
			children: (0, import_jsx_runtime.jsxs)(SheetContent, {
				side: narrow ? "bottom" : "right",
				className: narrow ? "max-h-[88dvh] overflow-y-auto rounded-t-2xl" : "overflow-y-auto data-[side=right]:w-full data-[side=right]:sm:max-w-xl",
				onCloseAutoFocus: returnFocus,
				children: [(0, import_jsx_runtime.jsxs)(SheetHeader, {
					className: "sticky top-0 z-20 gap-1 border-b bg-popover/95 px-5 pt-5 pb-4 backdrop-blur-xl",
					children: [(0, import_jsx_runtime.jsxs)(SheetDescription, {
						className: "flex items-center gap-1.5 font-mono text-xs",
						children: [
							(body?.kind ?? detail?.kind) === "agent" ? "Agent · " : "",
							key,
							key && (0, import_jsx_runtime.jsx)(CopyKey, { value: key })
						]
					}), (0, import_jsx_runtime.jsx)(SheetTitle, {
						className: "pr-6 text-[17px] leading-snug font-semibold tracking-tight",
						children: title
					})]
				}), (0, import_jsx_runtime.jsx)("div", {
					className: "px-5 pt-1 pb-8",
					children: error ? (0, import_jsx_runtime.jsxs)("div", {
						role: "alert",
						className: "grid justify-items-start gap-2 text-sm",
						children: [(0, import_jsx_runtime.jsx)("p", {
							className: "text-destructive [overflow-wrap:anywhere]",
							children: error
						}), (0, import_jsx_runtime.jsx)(Button, {
							size: "sm",
							variant: "outline",
							onClick: () => setAttempt((n) => n + 1),
							children: "Try again"
						})]
					}) : !body ? (0, import_jsx_runtime.jsxs)("div", {
						className: "grid gap-3",
						children: [
							(0, import_jsx_runtime.jsx)(Skeleton, { className: "h-6 w-40" }),
							(0, import_jsx_runtime.jsx)(Skeleton, { className: "h-24" }),
							(0, import_jsx_runtime.jsx)(Skeleton, { className: "h-40" })
						]
					}) : (0, import_jsx_runtime.jsx)(ErrorBoundary, {
						label: "These details",
						onRetry: () => setAttempt((n) => n + 1),
						resetKey: `${detail?.kind}:${detail?.key}:${attempt}`,
						children: body.kind === "task" ? (0, import_jsx_runtime.jsx)(TaskBody, { t: body.v }, body.v.key) : (0, import_jsx_runtime.jsx)(AgentBody, { a: body.v })
					})
				})]
			})
		});
	}
	var STEP$1 = {
		done: {
			dot: "bg-success",
			text: "",
			word: "Done"
		},
		current: {
			dot: "bg-info desk-pulse",
			text: "text-info",
			word: "Now"
		},
		waiting: {
			dot: "bg-warning",
			text: "text-warning",
			word: "Waiting"
		},
		failed: {
			dot: "bg-destructive",
			text: "text-destructive",
			word: "Failed"
		},
		blocked: {
			dot: "bg-destructive",
			text: "text-destructive",
			word: "Blocked"
		},
		cancelled: {
			dot: "bg-muted-foreground/50",
			text: "text-muted-foreground",
			word: "Cancelled"
		},
		pending: {
			dot: "bg-border",
			text: "text-muted-foreground",
			word: "Not reached"
		}
	};
	function Pipeline$1({ t }) {
		const steps = taskPipeline(t);
		return (0, import_jsx_runtime.jsx)("ol", {
			className: "grid",
			children: steps.map((s, i) => {
				const v = STEP$1[s.state], took = s.at && s.until ? duration(s.at, s.until) : null;
				return (0, import_jsx_runtime.jsxs)("li", {
					className: "grid grid-cols-[14px_minmax(0,1fr)] gap-x-3",
					children: [(0, import_jsx_runtime.jsxs)("span", {
						className: "relative flex justify-center",
						"aria-hidden": true,
						children: [(0, import_jsx_runtime.jsx)("span", { className: cn("relative z-10 mt-[5px] size-2.5 rounded-full ring-4 ring-background", v.dot) }), i < steps.length - 1 && (0, import_jsx_runtime.jsx)("span", { className: "absolute top-4 bottom-0 w-px bg-border" })]
					}), (0, import_jsx_runtime.jsxs)("div", {
						className: cn("grid min-w-0 gap-0.5", i < steps.length - 1 && "pb-3.5"),
						children: [
							(0, import_jsx_runtime.jsxs)("span", {
								className: "flex min-w-0 flex-wrap items-baseline gap-x-2 text-sm",
								children: [
									(0, import_jsx_runtime.jsx)("span", {
										className: cn("font-medium", s.state === "pending" && "text-muted-foreground"),
										children: s.label
									}),
									(0, import_jsx_runtime.jsx)("span", {
										className: cn("text-xs", v.text || "text-muted-foreground"),
										children: v.word
									}),
									s.at && (0, import_jsx_runtime.jsxs)("span", {
										className: "num text-xs text-muted-foreground",
										title: when(s.at),
										children: [
											ago(s.at),
											" ago",
											took && ` · took ${took}`
										]
									})
								]
							}),
							s.detail && (0, import_jsx_runtime.jsx)("span", {
								className: cn("text-xs [overflow-wrap:anywhere]", s.state === "failed" || s.state === "blocked" ? "text-destructive" : "text-muted-foreground"),
								children: s.detail
							}),
							s.href && (0, import_jsx_runtime.jsx)("a", {
								href: s.href,
								target: "_blank",
								rel: "noopener noreferrer",
								className: "w-fit text-xs font-medium text-foreground underline underline-offset-2 hover:text-info",
								children: "Open pull request on GitHub"
							})
						]
					})]
				}, s.key);
			})
		});
	}
	// src/components/delivery.tsx
	function DeliveryTrack({ v, className }) {
		const n = DELIVERY_STAGES.length;
		return (0, import_jsx_runtime.jsx)("span", {
			role: "img",
			"aria-label": v.index === null ? v.label : `${v.label}, step ${v.index + 1} of ${n}`,
			className: cn("flex items-center gap-[3px]", className),
			children: DELIVERY_STAGES.map(([k, label], i) => (0, import_jsx_runtime.jsx)("i", {
				title: label,
				className: cn("h-1.5 flex-1 rounded-full transition-colors", v.index === null ? "bg-border" : i < v.index ? "bg-foreground/40" : i === v.index ? DOT[v.tone] : "bg-border")
			}, k))
		});
	}
	function DeliveryRow({ i }) {
		const { open } = useDesk();
		const v = deliveryView(i);
		return (0, import_jsx_runtime.jsx)(PanelRow, {
			onClick: () => open({
				kind: "task",
				key: i.task
			}),
			label: `${i.title}, ${v.label}`,
			className: "items-center",
			title: i.title,
			meta: (0, import_jsx_runtime.jsxs)("span", {
				className: "grid gap-1.5",
				children: [(0, import_jsx_runtime.jsxs)("span", { children: [
					(0, import_jsx_runtime.jsx)(TaskKey, { k: i.task }),
					v.evidence.length > 0 && (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [" · ", v.evidence.join(" · ")] }),
					i.updated_at && (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
						" · ",
						ago(i.updated_at),
						" ago"
					] })
				] }), (0, import_jsx_runtime.jsx)(DeliveryTrack, {
					v,
					className: "max-w-[22rem]"
				})]
			}),
			trail: (0, import_jsx_runtime.jsx)(Status, {
				value: i.stage,
				label: v.label,
				tone: v.tone
			})
		});
	}
	function DeliveryPanel({ items, limit, action, expandable }) {
		const [all, setAll] = (0, import__desk_react.useState)(false);
		if (items === void 0) return (0, import_jsx_runtime.jsx)(Panel, {
			title: "Code missions",
			description: "Each on its own pipeline",
			children: (0, import_jsx_runtime.jsx)(PanelEmpty, {
				title: "Not reported",
				children: "This API version does not report code missions."
			})
		});
		const shown = limit && !all ? items.slice(0, limit) : items;
		return (0, import_jsx_runtime.jsxs)(Panel, {
			title: "Code missions",
			count: items.length,
			description: "Each row is one task on its own pipeline, detected to measured",
			action,
			children: [shown.length ? shown.map((i) => (0, import_jsx_runtime.jsx)(DeliveryRow, { i }, i.task)) : (0, import_jsx_runtime.jsx)(PanelEmpty, {
				title: "No code mission in flight",
				children: "Missions appear here from detection until their effect is measured."
			}), expandable && items.length > shown.length && (0, import_jsx_runtime.jsxs)("button", {
				type: "button",
				onClick: () => setAll(true),
				className: "flex w-full items-center justify-center px-4 py-2.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-muted/40 hover:text-foreground",
				children: [
					"Show all ",
					items.length,
					" · ",
					items.length - shown.length,
					" more"
				]
			})]
		});
	}
	// src/lib/work-groups.ts
	function isOpen(key, tasks, ctx) {
		if (key === "attention") return true;
		if (!ctx.overview || ctx.searching) return true;
		return ctx.manual ?? false;
	}
	var pinned = (tasks) => tasks.filter((t) => t.priority === "P0");
	function signals(tasks) {
		const n = (f) => tasks.filter(f).length;
		const p0 = n((t) => t.priority === "P0"), p1 = n((t) => t.priority === "P1"), high = n((t) => t.risk === "HIGH" || t.risk === "CRITICAL");
		return [
			p0 && `${p0} P0`,
			p1 && `${p1} P1`,
			high && `${high} high risk`
		].filter(Boolean);
	}
	var arrived = (tasks, seen) => tasks.filter((t) => !seen.has(t.key)).length;
	var closedScope = (loaded, truncated = 0) => truncated ? `showing newest ${loaded} of ${loaded + truncated}` : null;
	var searchScope = (searching, coversClosed, loaded, truncated = 0) => searching && coversClosed && truncated ? `Search covers the newest ${loaded} closed tasks; ${truncated} older are not included.` : null;
	// src/lib/use-reasons.ts
	var cache = new Map();
	var inflight = new Set();
	var MAX = 8;
	function useReasons(d) {
		const stopped = d.tasks.filter((t) => ["BLOCKED", "FAILED"].includes(t.status)).slice(0, MAX);
		const signature = stopped.map((t) => `${t.key}@${t.updated_at}`).join(",");
		const [, bump] = (0, import__desk_react.useState)(0);
		(0, import__desk_react.useEffect)(() => {
			let live = true;
			for (const id of signature ? signature.split(",") : []) {
				if (cache.has(id) || inflight.has(id)) continue;
				inflight.add(id);
				api(`/tasks/${encodeURIComponent(id.slice(0, id.indexOf("@")))}`).then((t) => {
					const b = story(t).blocker;
					cache.set(id, b && b !== "unrecorded" ? b : null);
				}).catch(() => cache.set(id, null)).finally(() => {
					inflight.delete(id);
					if (live) bump((n) => n + 1);
				});
			}
			return () => {
				live = false;
			};
		}, [signature]);
		const out = {};
		for (const t of stopped) {
			const r = cache.get(`${t.key}@${t.updated_at}`);
			if (r) out[t.key] = r;
		}
		return out;
	}
	// src/lib/code-task.ts
	function codeChoice(codeFiles) {
		const all = Object.entries(codeFiles ?? {});
		return all.length === 1 && all[0][1].length ? {
			project: all[0][0],
			files: all[0][1]
		} : null;
	}
	function codeFields(choice, picked, success) {
		const paths = choice ? choice.files.filter((f) => picked.includes(f)) : [];
		if (!choice || !paths.length || success.trim().length < 10) return null;
		return {
			agent: "developer",
			project: choice.project,
			risk_level: "LOW",
			code_paths: paths
		};
	}
	var NONE = "none";
	function taskBody(f, code) {
		const success_criteria = f.success.trim() || void 0;
		if (code !== null) return {
			text: f.text,
			priority: "P2",
			success_criteria,
			...code
		};
		const opt = (v) => v === "none" ? void 0 : v;
		return {
			text: f.text,
			agent: f.agent,
			priority: f.priority,
			risk_level: f.risk,
			title: f.title.trim() || void 0,
			objective: f.objective.trim() || void 0,
			success_criteria,
			business_unit: opt(f.unit),
			project: opt(f.project),
			goal: f.goal === "none" ? void 0 : Number(f.goal)
		};
	}
	// src/components/ui/textarea.tsx
	function Textarea({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)("textarea", {
			"data-slot": "textarea",
			className: cn("flex field-sizing-content min-h-16 w-full rounded-lg border border-input bg-transparent px-2.5 py-2 text-base transition-colors outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:bg-input/50 disabled:opacity-50 aria-invalid:border-destructive aria-invalid:ring-3 aria-invalid:ring-destructive/20 md:text-sm dark:bg-input/30 dark:disabled:bg-input/80 dark:aria-invalid:border-destructive/50 dark:aria-invalid:ring-destructive/40", className),
			...props
		});
	}
	// src/pages/tasks.tsx
	function Pick({ label, value, onChange, options, none }) {
		return (0, import_jsx_runtime.jsxs)("label", {
			className: "grid gap-1.5 text-[13px] font-medium",
			children: [label, (0, import_jsx_runtime.jsxs)(Select, {
				value,
				onValueChange: onChange,
				children: [(0, import_jsx_runtime.jsx)(SelectTrigger, {
					className: "w-full font-normal",
					children: (0, import_jsx_runtime.jsx)(SelectValue, {})
				}), (0, import_jsx_runtime.jsxs)(SelectContent, { children: [none && (0, import_jsx_runtime.jsx)(SelectItem, {
					value: "none",
					children: none
				}), options.map(([v, l]) => (0, import_jsx_runtime.jsx)(SelectItem, {
					value: v,
					children: l
				}, v))] })]
			})]
		});
	}
	var CHECK = "size-4 shrink-0 rounded accent-primary outline-none focus-visible:ring-3 focus-visible:ring-ring/50";
	function CreateTask({ open, onOpenChange }) {
		const returnFocus = useReturnFocus();
		const d = useData();
		const { command, seed, sending: busy, startSend, settleSend } = useDesk();
		const { setDraft } = useDraft();
		const blank = {
			title: "",
			text: "",
			objective: "",
			success: "",
			unit: NONE,
			project: NONE,
			goal: NONE,
			agent: "ceo",
			priority: "P2",
			risk: "LOW"
		};
		const [f, setF] = (0, import__desk_react.useState)(() => ({
			...blank,
			text: seed.text
		}));
		const choice = codeChoice(d.catalog?.code_files);
		const [picked, setPicked] = (0, import__desk_react.useState)(null);
		const [refused, setRefused] = (0, import__desk_react.useState)(null);
		const code = picked === null ? null : codeFields(choice, picked, f.success);
		const set = (k) => (v) => setF((x) => ({
			...x,
			[k]: v,
			...k === "unit" ? {
				project: NONE,
				goal: NONE
			} : k === "project" ? { goal: NONE } : {}
		}));
		const projects = (d.catalog?.projects ?? []).filter((p) => f.unit === "none" || p.business_unit === f.unit);
		const goals = (d.catalog?.goals ?? []).filter((g) => f.project === "none" ? f.unit === "none" || projects.some((p) => p.key === g.project) : g.project === f.project);
		const submit = async (e) => {
			e.preventDefault();
			if (picked !== null && code === null) return;
			const key = startSend();
			if (key === null) return;
			const body = taskBody(f, code);
			setRefused(null);
			const ok = await command(body, setRefused);
			settleSend(key, !!ok);
			if (ok) {
				setF(blank);
				setPicked(null);
				setDraft((cur) => homeAfterCreate(cur, seed.text, body.text));
			}
		};
		const agentName = d.agents.find((a) => a.key === f.agent)?.name ?? f.agent;
		return (0, import_jsx_runtime.jsx)(Dialog, {
			open,
			onOpenChange,
			children: (0, import_jsx_runtime.jsx)(DialogContent, {
				className: "max-h-[90dvh] overflow-y-auto sm:max-w-xl",
				onCloseAutoFocus: returnFocus,
				showCloseButton: !busy,
				onEscapeKeyDown: (e) => {
					if (busy) e.preventDefault();
				},
				onInteractOutside: (e) => {
					if (busy) e.preventDefault();
				},
				children: (0, import_jsx_runtime.jsxs)("form", {
					onSubmit: submit,
					className: "grid gap-5",
					children: [
						(0, import_jsx_runtime.jsxs)(DialogHeader, { children: [(0, import_jsx_runtime.jsxs)(DialogTitle, {
							className: "flex items-center gap-2",
							children: [(0, import_jsx_runtime.jsx)(Sparkles, { className: "size-4 text-brand" }), "New task"]
						}), (0, import_jsx_runtime.jsxs)(DialogDescription, { children: ["Describe the outcome you want. ", picked === null ? (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
							"It is recorded as a READY task for ",
							agentName,
							"; nothing runs until an agent picks it up."
						] }) : (0, import_jsx_runtime.jsx)(import_jsx_runtime.Fragment, { children: "It waits in BACKLOG; creating it runs nothing. It can start once it is marked READY, which needs a Stage C authorization." })] })] }),
						(0, import_jsx_runtime.jsxs)("fieldset", {
							disabled: busy,
							className: "grid min-w-0 gap-5",
							children: [
								(0, import_jsx_runtime.jsxs)("label", {
									className: "grid gap-1.5 text-[13px] font-medium",
									children: ["What should happen?", (0, import_jsx_runtime.jsx)(Textarea, {
										value: f.text,
										onChange: (e) => set("text")(e.target.value),
										required: true,
										minLength: 3,
										maxLength: 2e3,
										rows: 4,
										autoFocus: true,
										placeholder: "e.g. Find why trial users abandon Seerxo checkout and propose two fixes",
										className: "font-normal"
									})]
								}),
								choice && (0, import_jsx_runtime.jsxs)("div", {
									className: "grid gap-3 text-[13px]",
									children: [(0, import_jsx_runtime.jsxs)("label", {
										className: "flex min-h-11 w-fit items-center gap-2.5 font-medium sm:min-h-9",
										children: [(0, import_jsx_runtime.jsx)("input", {
											type: "checkbox",
											className: CHECK,
											checked: picked !== null,
											onChange: (e) => setPicked(e.target.checked ? [] : null)
										}), "This task changes code"]
									}), picked !== null && (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [(0, import_jsx_runtime.jsxs)("fieldset", {
										className: "grid min-w-0 gap-1.5",
										children: [(0, import_jsx_runtime.jsx)("legend", {
											className: "mb-1.5 font-medium",
											children: "Files it may change"
										}), (0, import_jsx_runtime.jsx)("div", {
											className: "panel min-w-0 divide-y divide-border/70",
											children: choice.files.map((p) => (0, import_jsx_runtime.jsxs)("label", {
												className: "flex min-h-11 min-w-0 items-center gap-2.5 px-3 font-mono text-xs [overflow-wrap:anywhere] sm:min-h-9",
												children: [(0, import_jsx_runtime.jsx)("input", {
													type: "checkbox",
													className: CHECK,
													checked: picked.includes(p),
													onChange: (e) => setPicked((x) => e.target.checked ? [...x ?? [], p] : (x ?? []).filter((y) => y !== p))
												}), p]
											}, p))
										})]
									}), (0, import_jsx_runtime.jsxs)("label", {
										className: "grid gap-1.5 font-medium",
										children: ["Success criteria", (0, import_jsx_runtime.jsx)(Textarea, {
											value: f.success,
											onChange: (e) => set("success")(e.target.value),
											required: true,
											minLength: 10,
											maxLength: 2e3,
											rows: 2,
											placeholder: "How the reviewers and you will know it is done",
											className: "font-normal"
										})]
									})] })]
								}),
								picked === null && (0, import_jsx_runtime.jsxs)(Collapsible, {
									defaultOpen: f.success !== "",
									children: [(0, import_jsx_runtime.jsxs)(CollapsibleTrigger, {
										className: "group flex min-h-9 items-center gap-1.5 text-[13px] text-muted-foreground hover:text-foreground",
										children: [
											(0, import_jsx_runtime.jsx)(ChevronRight, { className: "size-4 shrink-0 transition-transform group-data-[state=open]:rotate-90" }),
											(0, import_jsx_runtime.jsx)("span", {
												className: "shrink-0",
												children: "More options"
											}),
											(0, import_jsx_runtime.jsx)("span", {
												className: "min-w-0 text-left text-xs",
												children: "· owner, project, priority, success criteria"
											})
										]
									}), (0, import_jsx_runtime.jsxs)(CollapsibleContent, {
										className: "grid gap-4 pt-3",
										children: [
											(0, import_jsx_runtime.jsxs)("label", {
												className: "grid gap-1.5 text-[13px] font-medium",
												children: ["Title", (0, import_jsx_runtime.jsx)(Input, {
													value: f.title,
													onChange: (e) => set("title")(e.target.value),
													minLength: 3,
													maxLength: 200,
													placeholder: "Defaults to the first line of the request",
													className: "font-normal"
												})]
											}),
											(0, import_jsx_runtime.jsxs)("div", {
												className: "grid gap-3 sm:grid-cols-2",
												children: [(0, import_jsx_runtime.jsxs)("label", {
													className: "grid gap-1.5 text-[13px] font-medium",
													children: ["Objective", (0, import_jsx_runtime.jsx)(Textarea, {
														value: f.objective,
														onChange: (e) => set("objective")(e.target.value),
														maxLength: 2e3,
														rows: 2,
														placeholder: "The outcome, not the steps",
														className: "font-normal"
													})]
												}), (0, import_jsx_runtime.jsxs)("label", {
													className: "grid gap-1.5 text-[13px] font-medium",
													children: ["Success criteria", (0, import_jsx_runtime.jsx)(Textarea, {
														value: f.success,
														onChange: (e) => set("success")(e.target.value),
														minLength: 3,
														maxLength: 2e3,
														rows: 2,
														placeholder: "How we will know it is done",
														className: "font-normal"
													})]
												})]
											}),
											(0, import_jsx_runtime.jsxs)("div", {
												className: "grid gap-3 sm:grid-cols-3",
												children: [
													(0, import_jsx_runtime.jsx)(Pick, {
														label: "Business unit",
														value: f.unit,
														onChange: set("unit"),
														none: "Company-wide",
														options: (d.portfolio ?? []).map((u) => [u.key, u.name])
													}),
													(0, import_jsx_runtime.jsx)(Pick, {
														label: "Project",
														value: f.project,
														onChange: set("project"),
														none: "None",
														options: projects.map((p) => [p.key, p.name])
													}),
													(0, import_jsx_runtime.jsx)(Pick, {
														label: "Goal",
														value: f.goal,
														onChange: set("goal"),
														none: "None",
														options: goals.map((g) => [String(g.id), g.title])
													})
												]
											}),
											(0, import_jsx_runtime.jsxs)("div", {
												className: "grid gap-3 sm:grid-cols-3",
												children: [
													(0, import_jsx_runtime.jsx)(Pick, {
														label: "Agent",
														value: f.agent,
														onChange: set("agent"),
														options: d.agents.filter((a) => a.enabled !== false || a.key === "ceo").map((a) => [a.key, a.name])
													}),
													(0, import_jsx_runtime.jsx)(Pick, {
														label: "Priority",
														value: f.priority,
														onChange: set("priority"),
														options: [
															"P0",
															"P1",
															"P2",
															"P3",
															"P4"
														].map((p) => [p, p])
													}),
													(0, import_jsx_runtime.jsx)(Pick, {
														label: "Risk",
														value: f.risk,
														onChange: set("risk"),
														options: [
															"LOW",
															"MEDIUM",
															"HIGH"
														].map((r) => [r, r])
													})
												]
											})
										]
									})]
								})
							]
						}),
						refused && (0, import_jsx_runtime.jsxs)("p", {
							role: "alert",
							className: "text-[13px] text-destructive [overflow-wrap:anywhere]",
							children: ["Not created: ", refused]
						}),
						(0, import_jsx_runtime.jsx)(DialogFooter, { children: (0, import_jsx_runtime.jsx)(Button, {
							type: "submit",
							disabled: busy || f.text.trim().length < 3 || picked !== null && code === null,
							className: "h-10 px-4",
							children: busy ? "Recording…" : picked !== null ? "Create code task" : f.agent === "ceo" ? "Send to the CEO" : "Create READY task"
						}) })
					]
				})
			})
		});
	}
	var ACTIVE = [
		"attention",
		"running",
		"review",
		"next",
		"waiting"
	];
	var FILTERS = [
		{
			key: "active",
			label: "Active"
		},
		...GROUPS.map((g) => ({
			key: g.key,
			label: g.label
		})),
		{
			key: "all",
			label: "All"
		}
	];
	var asFilter = (k) => FILTERS.some((f) => f.key === k) ? k : "active";
	function TaskLine({ t, reason, paused }) {
		const { open } = useDesk();
		const mission = useData().improvements?.find((i) => i.task === t.key);
		const mv = mission && deliveryView(mission);
		const g = groupOf(t.status);
		const tone = GROUPS.find((x) => x.key === g).tone;
		const changed = useChange("task", t.key);
		return (0, import_jsx_runtime.jsx)(PanelRow, {
			onClick: () => open({
				kind: "task",
				key: t.key
			}),
			label: `${t.title}: ${t.status}`,
			className: changed && "desk-flash",
			lead: (0, import_jsx_runtime.jsx)(Dot, {
				tone,
				live: t.status === "IN_PROGRESS"
			}),
			title: (0, import_jsx_runtime.jsxs)("span", {
				className: "flex min-w-0 items-center gap-2",
				children: [
					(0, import_jsx_runtime.jsx)("span", {
						className: "truncate",
						children: t.title
					}),
					(0, import_jsx_runtime.jsx)(ChangeMark, { c: changed }),
					t.priority !== "P2" && (0, import_jsx_runtime.jsx)(Tag, {
						tone: priorityTone(t.priority),
						children: t.priority
					}),
					t.risk !== "LOW" && (0, import_jsx_runtime.jsxs)(Tag, {
						tone: t.risk === "HIGH" || t.risk === "CRITICAL" ? "warning" : "neutral",
						className: "max-sm:hidden",
						children: [t.risk, " risk"]
					})
				]
			}),
			meta: (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
				(0, import_jsx_runtime.jsx)("span", {
					className: "font-mono text-xs",
					children: t.key
				}),
				" · ",
				nextLine(t, {
					reason,
					paused
				}),
				mv && (0, import_jsx_runtime.jsxs)("span", {
					className: "mt-1 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground",
					children: [
						(0, import_jsx_runtime.jsx)("span", {
							className: "font-medium text-foreground/80",
							children: "Code mission"
						}),
						(0, import_jsx_runtime.jsx)(Status, {
							value: mission.stage,
							label: mv.label,
							tone: mv.tone
						}),
						mv.evidence.length > 0 && (0, import_jsx_runtime.jsx)("span", { children: mv.evidence.join(" · ") }),
						(0, import_jsx_runtime.jsx)(DeliveryTrack, {
							v: mv,
							className: "w-28 max-sm:hidden"
						})
					]
				})
			] }),
			tone: g === "attention" ? "danger" : void 0,
			trail: (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
				(0, import_jsx_runtime.jsx)("span", {
					className: "max-lg:hidden",
					children: [t.agent ?? "unassigned", t.business_unit].filter(Boolean).join(" · ")
				}),
				t.origin && (0, import_jsx_runtime.jsxs)("span", {
					className: "max-w-[9rem] truncate max-xl:hidden",
					title: t.origin.reason ?? t.origin.trigger ?? void 0,
					children: [
						t.origin.automatic ? "auto" : "from",
						" ",
						t.origin.by
					]
				}),
				(0, import_jsx_runtime.jsx)("span", {
					className: "num max-sm:hidden",
					children: ago(t.updated_at)
				}),
				(0, import_jsx_runtime.jsx)(Status, {
					value: t.status,
					tone
				}),
				(0, import_jsx_runtime.jsx)(ChevronRight, { className: "size-4 text-muted-foreground/40 max-sm:hidden" })
			] })
		});
	}
	function TasksPage() {
		const d = useData();
		const { route, go, compose } = useDesk();
		const filter = asFilter(route.key);
		const [query, setQuery] = (0, import__desk_react.useState)("");
		const [unit, setUnit] = (0, import__desk_react.useState)("all");
		const [manual, setManual] = (0, import__desk_react.useState)({});
		const seen = (0, import__desk_react.useRef)(null);
		if (seen.current === null && d.tasks.length) seen.current = new Set(d.tasks.map((t) => t.key));
		const reasons = useReasons(d);
		const paused = d.control.agents_paused;
		const q = query.trim().toLocaleLowerCase();
		const matches = (t) => (unit === "all" || t.business_unit === unit) && (!q || [
			t.key,
			t.title,
			t.agent,
			t.business_unit,
			t.origin?.trigger,
			t.origin?.by
		].filter(Boolean).join(" ").toLocaleLowerCase().includes(q));
		const inFilter = (status, f) => f === "all" || (f === "active" ? ACTIVE.includes(groupOf(status)) : groupOf(status) === f);
		const count = (f) => d.task_counts ? Object.entries(d.task_counts).reduce((n, [s, c]) => n + (inFilter(s, f) ? c : 0), 0) : d.tasks.filter((t) => inFilter(t.status, f)).length;
		const tasks = d.tasks.filter((t) => inFilter(t.status, filter) && matches(t)).sort((a, b) => a.priority.localeCompare(b.priority) || b.updated_at.localeCompare(a.updated_at));
		const groups = GROUPS.filter((g) => filter === "all" || filter === "active" ? filter === "all" || ACTIVE.includes(g.key) : g.key === filter).map((g) => ({
			...g,
			tasks: tasks.filter((t) => groupOf(t.status) === g.key)
		})).filter((g) => g.tasks.length);
		const overview = filter === "active" || filter === "all";
		const searching = q !== "" || unit !== "all";
		const closedLoaded = d.tasks.filter((t) => groupOf(t.status) === "closed").length;
		const scope = searchScope(searching, filter === "all" || filter === "closed", closedLoaded, d.tasks_truncated);
		const reviewOldest = oldestUpdate(d.tasks, "REVIEW");
		const lead = d.task_lead_time;
		const changes = useChanges();
		return (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
			(0, import_jsx_runtime.jsx)(PageHeader, {
				title: pageTitle("tasks"),
				description: "Every task, what it is doing and what happens next.",
				children: (0, import_jsx_runtime.jsxs)(Button, {
					variant: "outline",
					className: "h-10",
					onClick: () => compose(true),
					children: [(0, import_jsx_runtime.jsx)(Sparkles, {}), "New task"]
				})
			}),
			(0, import_jsx_runtime.jsxs)("div", {
				className: "grid gap-3",
				children: [
					(0, import_jsx_runtime.jsx)("nav", {
						"aria-label": "Filter work",
						className: "task-filters-scroll -mx-1 flex flex-nowrap gap-1 px-1 pb-1",
						children: FILTERS.map((f) => {
							const n = count(f.key);
							const on = filter === f.key;
							if (!n && !on && f.key !== "active" && f.key !== "all") return null;
							return (0, import_jsx_runtime.jsxs)("button", {
								"aria-current": on ? "true" : void 0,
								onClick: () => go("tasks", f.key === "active" ? void 0 : f.key),
								className: cn("inline-flex h-9 shrink-0 items-center gap-1.5 rounded-full border px-3.5 text-[13px] transition-colors duration-150", on ? "border-foreground/15 bg-foreground text-background" : "border-border bg-card text-muted-foreground hover:text-foreground"),
								children: [f.label, (0, import_jsx_runtime.jsx)("span", {
									className: cn("num text-xs", on ? "text-background/70" : "text-muted-foreground"),
									children: n
								})]
							}, f.key);
						})
					}),
					(0, import_jsx_runtime.jsxs)("div", {
						className: "grid gap-2 sm:grid-cols-[minmax(0,1fr)_220px]",
						children: [(0, import_jsx_runtime.jsxs)("div", {
							className: "relative",
							children: [(0, import_jsx_runtime.jsx)(Search, { className: "pointer-events-none absolute top-1/2 left-3 size-3.5 -translate-y-1/2 text-muted-foreground" }), (0, import_jsx_runtime.jsx)(Input, {
								type: "search",
								value: query,
								onChange: (e) => setQuery(e.target.value),
								placeholder: "Find a task, agent or trigger…",
								"aria-label": "Find a task",
								className: "h-10 pl-9"
							})]
						}), (0, import_jsx_runtime.jsxs)(Select, {
							value: unit,
							onValueChange: setUnit,
							children: [(0, import_jsx_runtime.jsx)(SelectTrigger, {
								className: "h-10 w-full",
								"aria-label": "Filter by business unit",
								children: (0, import_jsx_runtime.jsx)(SelectValue, {})
							}), (0, import_jsx_runtime.jsxs)(SelectContent, { children: [(0, import_jsx_runtime.jsx)(SelectItem, {
								value: "all",
								children: "All business units"
							}), [...new Set(d.tasks.map((t) => t.business_unit).filter(Boolean))].sort().map((u) => (0, import_jsx_runtime.jsx)(SelectItem, {
								value: u,
								children: u
							}, u))] })]
						})]
					}),
					scope && (0, import_jsx_runtime.jsx)("p", {
						role: "status",
						className: "text-xs text-muted-foreground",
						children: scope
					}),
					lead && (0, import_jsx_runtime.jsxs)("p", {
						className: "text-xs text-muted-foreground",
						children: [
							"Median lead time, created → done, last 30 days: ",
							(0, import_jsx_runtime.jsx)("b", {
								className: "num font-medium text-foreground",
								children: lead.median_hours === null ? "no completions" : `${lead.median_hours} h`
							}),
							` · ${lead.sample_size} completed · ${lead.review_pending} awaiting review`
						]
					})
				]
			}),
			groups.length ? groups.map((g) => {
				const open = isOpen(g.key, g.tasks, {
					overview,
					searching,
					manual: manual[g.key]
				});
				const fresh = seen.current ? arrived(g.tasks, seen.current) : 0;
				const sig = signals(g.tasks);
				const moved = open ? 0 : g.tasks.filter((t) => changes[`task:${t.key}`] && !pinned([t]).length).length;
				return (0, import_jsx_runtime.jsxs)("section", {
					"aria-label": g.label,
					className: "panel min-w-0 divide-y divide-border/70 overflow-hidden",
					children: [(0, import_jsx_runtime.jsxs)("button", {
						type: "button",
						"aria-expanded": open,
						disabled: g.key === "attention",
						onClick: () => setManual((m) => ({
							...m,
							[g.key]: !open
						})),
						className: cn(moved > 0 && "desk-flash", "flex min-h-11 w-full min-w-0 flex-wrap items-center gap-x-2.5 gap-y-1 px-4 py-2.5 text-left transition-colors enabled:hover:bg-muted/40 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring disabled:cursor-default"),
						children: [
							g.key !== "attention" && (0, import_jsx_runtime.jsx)(ChevronRight, {
								"aria-hidden": true,
								className: cn("size-4 shrink-0 text-muted-foreground transition-transform duration-150", open && "rotate-90")
							}),
							(0, import_jsx_runtime.jsx)(Dot, { tone: g.tone }),
							(0, import_jsx_runtime.jsx)("span", {
								className: "text-[13px] font-semibold",
								children: g.label
							}),
							(0, import_jsx_runtime.jsx)("span", {
								className: "num rounded-full bg-muted px-1.5 text-[11px] leading-[18px] font-medium text-muted-foreground",
								children: g.tasks.length
							}),
							sig.map((x) => (0, import_jsx_runtime.jsx)(Tag, {
								tone: x.endsWith("P0") || x.endsWith("high risk") ? "danger" : "warning",
								children: x
							}, x)),
							g.key === "attention" && attentionBreakdown(g.tasks) && (0, import_jsx_runtime.jsx)("span", {
								className: "text-xs text-muted-foreground",
								children: attentionBreakdown(g.tasks)
							}),
							g.key === "review" && reviewOldest && (0, import_jsx_runtime.jsxs)("span", {
								className: "text-xs text-muted-foreground",
								children: ["oldest untouched ", ago(reviewOldest)]
							}),
							fresh > 0 && (0, import_jsx_runtime.jsxs)("span", {
								className: "rounded-full bg-info/10 px-1.5 text-[11px] leading-[18px] font-medium text-info",
								children: [
									"+",
									fresh,
									" new"
								]
							}),
							moved > 0 && (0, import_jsx_runtime.jsxs)("span", {
								className: "rounded-full bg-info/10 px-1.5 text-[11px] leading-[18px] font-medium text-info",
								children: [moved, " just changed"]
							}),
							g.key !== "attention" && (0, import_jsx_runtime.jsx)("span", {
								className: "ml-auto text-xs text-muted-foreground",
								children: [g.key === "closed" && closedScope(closedLoaded, d.tasks_truncated), open ? "Hide" : `Show all ${g.tasks.length}`].filter(Boolean).join(" · ")
							})
						]
					}), (open ? g.tasks : pinned(g.tasks)).map((t) => (0, import_jsx_runtime.jsx)(TaskLine, {
						t,
						reason: reasons[t.key],
						paused
					}, t.key))]
				}, g.key);
			}) : (0, import_jsx_runtime.jsx)("div", {
				className: "panel",
				children: (0, import_jsx_runtime.jsx)(PanelEmpty, {
					title: q || unit !== "all" ? "No task matches" : filter === "active" ? "No active work" : "Nothing here",
					action: q || unit !== "all" ? (0, import_jsx_runtime.jsx)(Button, {
						size: "sm",
						variant: "outline",
						onClick: () => {
							setQuery("");
							setUnit("all");
						},
						children: "Clear search"
					}) : (0, import_jsx_runtime.jsxs)(Button, {
						size: "sm",
						variant: "outline",
						onClick: () => compose(true),
						children: [(0, import_jsx_runtime.jsx)(Sparkles, {}), "New task"]
					}),
					children: q || unit !== "all" ? "Try another word or business unit." : "A task is recorded when you or the CEO ask for work. Recording is not execution."
				})
			})
		] });
	}
	// src/components/ui/kbd.tsx
	function Kbd({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)("kbd", {
			"data-slot": "kbd",
			className: cn("pointer-events-none inline-flex h-5 w-fit min-w-5 items-center justify-center gap-1 rounded-sm bg-muted px-1 font-sans text-xs font-medium text-foreground/75 select-none in-data-[slot=tooltip-content]:bg-background/20 in-data-[slot=tooltip-content]:text-background dark:in-data-[slot=tooltip-content]:bg-background/10 [&_svg:not([class*='size-'])]:size-3", className),
			...props
		});
	}
	// src/components/ui/sonner.tsx
	var Toaster = ({ ...props }) => {
		const theme = props.theme ?? (document.documentElement.classList.contains("dark") ? "dark" : "light");
		return (0, import_jsx_runtime.jsx)(Toaster$1, {
			theme,
			className: "toaster group",
			icons: {
				success: (0, import_jsx_runtime.jsx)(CircleCheck, { className: "size-4" }),
				info: (0, import_jsx_runtime.jsx)(Info, { className: "size-4" }),
				warning: (0, import_jsx_runtime.jsx)(TriangleAlert, { className: "size-4" }),
				error: (0, import_jsx_runtime.jsx)(OctagonX, { className: "size-4" }),
				loading: (0, import_jsx_runtime.jsx)(LoaderCircle, { className: "size-4 animate-spin" })
			},
			style: {
				"--normal-bg": "var(--popover)",
				"--normal-text": "var(--popover-foreground)",
				"--normal-border": "var(--border)",
				"--border-radius": "var(--radius)"
			},
			toastOptions: { classNames: { toast: "cn-toast" } },
			...props
		});
	};
	// src/components/ui/tooltip.tsx
	function TooltipProvider({ delayDuration = 0, ...props }) {
		return (0, import_jsx_runtime.jsx)(Tooltip$2.Provider, {
			"data-slot": "tooltip-provider",
			delayDuration,
			...props
		});
	}
	function Tooltip$1({ ...props }) {
		return (0, import_jsx_runtime.jsx)(Tooltip$2.Root, {
			"data-slot": "tooltip",
			...props
		});
	}
	function TooltipTrigger({ ...props }) {
		return (0, import_jsx_runtime.jsx)(Tooltip$2.Trigger, {
			"data-slot": "tooltip-trigger",
			...props
		});
	}
	function TooltipContent({ className, sideOffset = 0, children, ...props }) {
		return (0, import_jsx_runtime.jsx)(Tooltip$2.Portal, { children: (0, import_jsx_runtime.jsxs)(Tooltip$2.Content, {
			"data-slot": "tooltip-content",
			sideOffset,
			className: cn("z-50 inline-flex w-fit max-w-xs origin-(--radix-tooltip-content-transform-origin) items-center gap-1.5 rounded-md bg-foreground px-3 py-1.5 text-xs text-background has-data-[slot=kbd]:pr-1.5 data-[side=bottom]:slide-in-from-top-2 data-[side=left]:slide-in-from-right-2 data-[side=right]:slide-in-from-left-2 data-[side=top]:slide-in-from-bottom-2 **:data-[slot=kbd]:relative **:data-[slot=kbd]:isolate **:data-[slot=kbd]:z-50 **:data-[slot=kbd]:rounded-sm data-[state=delayed-open]:animate-in data-[state=delayed-open]:fade-in-0 data-[state=delayed-open]:zoom-in-95 data-open:animate-in data-open:fade-in-0 data-open:zoom-in-95 data-closed:animate-out data-closed:fade-out-0 data-closed:zoom-out-95", className),
			...props,
			children: [children, (0, import_jsx_runtime.jsx)(Tooltip$2.Arrow, { className: "z-50 size-2.5 translate-y-[calc(-50%_-_2px)] rotate-45 rounded-[2px] bg-foreground fill-foreground" })]
		}) });
	}
	// \0desk:cmdk.mjs
	var Command$1 = DeskLibs.named["cmdk"].Command;
	// src/components/ui/command.tsx
	function Command({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)(Command$1, {
			"data-slot": "command",
			className: cn("flex size-full flex-col overflow-hidden rounded-xl! bg-popover p-1 text-popover-foreground", className),
			...props
		});
	}
	function CommandDialog({ title = "Command Palette", description = "Search for a command to run...", children, className, showCloseButton = false, onCloseAutoFocus, ...props }) {
		return (0, import_jsx_runtime.jsxs)(Dialog, {
			...props,
			children: [(0, import_jsx_runtime.jsxs)(DialogHeader, {
				className: "sr-only",
				children: [(0, import_jsx_runtime.jsx)(DialogTitle, { children: title }), (0, import_jsx_runtime.jsx)(DialogDescription, { children: description })]
			}), (0, import_jsx_runtime.jsx)(DialogContent, {
				className: cn("top-1/3 translate-y-0 overflow-hidden rounded-xl! p-0", className),
				showCloseButton,
				onCloseAutoFocus,
				children
			})]
		});
	}
	function CommandInput({ className, ...props }) {
		return (0, import_jsx_runtime.jsxs)("div", {
			"data-slot": "command-input-wrapper",
			className: "flex h-12 items-center gap-2.5 border-b px-4",
			children: [(0, import_jsx_runtime.jsx)(Search, { className: "size-4 shrink-0 text-muted-foreground" }), (0, import_jsx_runtime.jsx)(Command$1.Input, {
				"data-slot": "command-input",
				className: cn("h-full w-full bg-transparent text-[15px] outline-hidden placeholder:text-muted-foreground disabled:cursor-not-allowed disabled:opacity-50", className),
				...props
			})]
		});
	}
	function CommandList({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)(Command$1.List, {
			"data-slot": "command-list",
			className: cn("no-scrollbar max-h-72 scroll-py-1 overflow-x-hidden overflow-y-auto outline-none", className),
			...props
		});
	}
	function CommandEmpty({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)(Command$1.Empty, {
			"data-slot": "command-empty",
			className: cn("py-6 text-center text-sm", className),
			...props
		});
	}
	function CommandGroup({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)(Command$1.Group, {
			"data-slot": "command-group",
			className: cn("overflow-hidden pt-1.5 text-foreground **:[[cmdk-group-heading]]:px-2.5 **:[[cmdk-group-heading]]:pt-1.5 **:[[cmdk-group-heading]]:pb-1 **:[[cmdk-group-heading]]:text-[11px] **:[[cmdk-group-heading]]:font-medium **:[[cmdk-group-heading]]:text-muted-foreground", className),
			...props
		});
	}
	function CommandItem({ className, children, ...props }) {
		return (0, import_jsx_runtime.jsxs)(Command$1.Item, {
			"data-slot": "command-item",
			className: cn("group/command-item relative flex min-h-9 cursor-default items-center gap-2.5 rounded-sm px-2.5 py-1.5 text-[13px] outline-hidden select-none in-data-[slot=dialog-content]:rounded-lg! data-[disabled=true]:pointer-events-none data-[disabled=true]:opacity-50 data-selected:bg-muted data-selected:text-foreground [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4 [&>svg]:text-muted-foreground data-selected:*:[svg]:text-foreground", className),
			...props,
			children: [children, (0, import_jsx_runtime.jsx)(Check, { className: "ml-auto opacity-0 group-has-data-[slot=command-shortcut]/command-item:hidden group-data-[checked=true]/command-item:opacity-100" })]
		});
	}
	function CommandShortcut({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)("span", {
			"data-slot": "command-shortcut",
			className: cn("ml-auto font-mono text-[11px] tracking-wider text-muted-foreground/80 group-data-selected/command-item:text-muted-foreground", className),
			...props
		});
	}
	// src/hooks/use-mobile.ts
	var MOBILE_BREAKPOINT = 1024;
	function useIsMobile() {
		const [isMobile, setIsMobile] = import__desk_react.useState(void 0);
		import__desk_react.useEffect(() => {
			const mql = window.matchMedia(`(max-width: 1023px)`);
			const onChange = () => {
				setIsMobile(window.innerWidth < MOBILE_BREAKPOINT);
			};
			mql.addEventListener("change", onChange);
			setIsMobile(window.innerWidth < MOBILE_BREAKPOINT);
			return () => mql.removeEventListener("change", onChange);
		}, []);
		return !!isMobile;
	}
	// src/components/ui/sidebar.tsx
	var SIDEBAR_COOKIE_NAME = "sidebar_state";
	var SIDEBAR_COOKIE_MAX_AGE = 604800;
	var SIDEBAR_WIDTH = "16rem";
	var SIDEBAR_WIDTH_MOBILE = "18rem";
	var SIDEBAR_WIDTH_ICON = "3rem";
	var SIDEBAR_KEYBOARD_SHORTCUT = "b";
	var SidebarContext = import__desk_react.createContext(null);
	function useSidebar() {
		const context = import__desk_react.useContext(SidebarContext);
		if (!context) throw new Error("useSidebar must be used within a SidebarProvider.");
		return context;
	}
	function SidebarProvider({ defaultOpen = true, open: openProp, onOpenChange: setOpenProp, className, style, children, ...props }) {
		const isMobile = useIsMobile();
		const [openMobile, setOpenMobile] = import__desk_react.useState(false);
		const [_open, _setOpen] = import__desk_react.useState(defaultOpen);
		const open = openProp ?? _open;
		const setOpen = import__desk_react.useCallback((value) => {
			const openState = typeof value === "function" ? value(open) : value;
			if (setOpenProp) setOpenProp(openState);
			else _setOpen(openState);
			document.cookie = `${SIDEBAR_COOKIE_NAME}=${openState}; path=/; max-age=${SIDEBAR_COOKIE_MAX_AGE}`;
		}, [setOpenProp, open]);
		const toggleSidebar = import__desk_react.useCallback(() => {
			return isMobile ? setOpenMobile((open) => !open) : setOpen((open) => !open);
		}, [
			isMobile,
			setOpen,
			setOpenMobile
		]);
		import__desk_react.useEffect(() => {
			const handleKeyDown = (event) => {
				if (event.key === SIDEBAR_KEYBOARD_SHORTCUT && (event.metaKey || event.ctrlKey)) {
					event.preventDefault();
					toggleSidebar();
				}
			};
			window.addEventListener("keydown", handleKeyDown);
			return () => window.removeEventListener("keydown", handleKeyDown);
		}, [toggleSidebar]);
		const state = open ? "expanded" : "collapsed";
		const contextValue = import__desk_react.useMemo(() => ({
			state,
			open,
			setOpen,
			isMobile,
			openMobile,
			setOpenMobile,
			toggleSidebar
		}), [
			state,
			open,
			setOpen,
			isMobile,
			openMobile,
			setOpenMobile,
			toggleSidebar
		]);
		return (0, import_jsx_runtime.jsx)(SidebarContext.Provider, {
			value: contextValue,
			children: (0, import_jsx_runtime.jsx)("div", {
				"data-slot": "sidebar-wrapper",
				style: {
					"--sidebar-width": SIDEBAR_WIDTH,
					"--sidebar-width-icon": SIDEBAR_WIDTH_ICON,
					...style
				},
				className: cn("group/sidebar-wrapper flex min-h-svh w-full has-data-[variant=inset]:bg-sidebar", className),
				...props,
				children
			})
		});
	}
	function Sidebar({ side = "left", variant = "sidebar", collapsible = "offcanvas", className, children, dir, ...props }) {
		const { isMobile, state, openMobile, setOpenMobile } = useSidebar();
		if (collapsible === "none") return (0, import_jsx_runtime.jsx)("div", {
			"data-slot": "sidebar",
			className: cn("flex h-full w-(--sidebar-width) flex-col bg-sidebar text-sidebar-foreground", className),
			...props,
			children
		});
		if (isMobile) return (0, import_jsx_runtime.jsx)(Sheet, {
			open: openMobile,
			onOpenChange: setOpenMobile,
			...props,
			children: (0, import_jsx_runtime.jsxs)(SheetContent, {
				dir,
				"data-sidebar": "sidebar",
				"data-slot": "sidebar",
				"data-mobile": "true",
				className: "w-(--sidebar-width) bg-sidebar p-0 text-sidebar-foreground [&>button]:hidden",
				style: { "--sidebar-width": SIDEBAR_WIDTH_MOBILE },
				side,
				children: [(0, import_jsx_runtime.jsxs)(SheetHeader, {
					className: "sr-only",
					children: [(0, import_jsx_runtime.jsx)(SheetTitle, { children: "Sidebar" }), (0, import_jsx_runtime.jsx)(SheetDescription, { children: "Displays the mobile sidebar." })]
				}), (0, import_jsx_runtime.jsx)("div", {
					className: "flex h-full w-full flex-col",
					children
				})]
			})
		});
		return (0, import_jsx_runtime.jsxs)("div", {
			className: "group peer hidden text-sidebar-foreground lg:block",
			"data-state": state,
			"data-collapsible": state === "collapsed" ? collapsible : "",
			"data-variant": variant,
			"data-side": side,
			"data-slot": "sidebar",
			children: [(0, import_jsx_runtime.jsx)("div", {
				"data-slot": "sidebar-gap",
				className: cn("relative w-(--sidebar-width) bg-transparent transition-[width] duration-200 ease-linear", "group-data-[collapsible=offcanvas]:w-0", "group-data-[side=right]:rotate-180", variant === "floating" || variant === "inset" ? "group-data-[collapsible=icon]:w-[calc(var(--sidebar-width-icon)+(--spacing(4)))]" : "group-data-[collapsible=icon]:w-(--sidebar-width-icon)")
			}), (0, import_jsx_runtime.jsx)("div", {
				"data-slot": "sidebar-container",
				"data-side": side,
				className: cn("fixed inset-y-0 z-10 hidden h-svh w-(--sidebar-width) transition-[left,right,width] duration-200 ease-linear data-[side=left]:left-0 data-[side=left]:group-data-[collapsible=offcanvas]:left-[calc(var(--sidebar-width)*-1)] data-[side=right]:right-0 data-[side=right]:group-data-[collapsible=offcanvas]:right-[calc(var(--sidebar-width)*-1)] lg:flex", variant === "floating" || variant === "inset" ? "p-2 group-data-[collapsible=icon]:w-[calc(var(--sidebar-width-icon)+(--spacing(4))+2px)]" : "group-data-[collapsible=icon]:w-(--sidebar-width-icon) group-data-[side=left]:border-r group-data-[side=right]:border-l", className),
				...props,
				children: (0, import_jsx_runtime.jsx)("div", {
					"data-sidebar": "sidebar",
					"data-slot": "sidebar-inner",
					className: "flex size-full flex-col bg-sidebar group-data-[variant=floating]:rounded-lg group-data-[variant=floating]:shadow-sm group-data-[variant=floating]:ring-1 group-data-[variant=floating]:ring-sidebar-border",
					children
				})
			})]
		});
	}
	function SidebarTrigger({ className, onClick, ...props }) {
		const { toggleSidebar } = useSidebar();
		return (0, import_jsx_runtime.jsxs)(Button, {
			"data-sidebar": "trigger",
			"data-slot": "sidebar-trigger",
			variant: "ghost",
			size: "icon-sm",
			className: cn(className),
			onClick: (event) => {
				onClick?.(event);
				toggleSidebar();
			},
			...props,
			children: [(0, import_jsx_runtime.jsx)(PanelLeft, {}), (0, import_jsx_runtime.jsx)("span", {
				className: "sr-only",
				children: "Toggle Sidebar"
			})]
		});
	}
	function SidebarInset({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)("main", {
			"data-slot": "sidebar-inset",
			className: cn("relative flex w-full flex-1 flex-col bg-background md:peer-data-[variant=inset]:m-2 md:peer-data-[variant=inset]:ml-0 md:peer-data-[variant=inset]:rounded-xl md:peer-data-[variant=inset]:shadow-sm md:peer-data-[variant=inset]:peer-data-[state=collapsed]:ml-2", className),
			...props
		});
	}
	function SidebarHeader({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)("div", {
			"data-slot": "sidebar-header",
			"data-sidebar": "header",
			className: cn("flex flex-col gap-2 p-2", className),
			...props
		});
	}
	function SidebarFooter({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)("div", {
			"data-slot": "sidebar-footer",
			"data-sidebar": "footer",
			className: cn("flex flex-col gap-2 p-2", className),
			...props
		});
	}
	function SidebarContent({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)("div", {
			"data-slot": "sidebar-content",
			"data-sidebar": "content",
			className: cn("no-scrollbar flex min-h-0 flex-1 flex-col gap-0 overflow-auto group-data-[collapsible=icon]:overflow-hidden", className),
			...props
		});
	}
	function SidebarMenu({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)("ul", {
			"data-slot": "sidebar-menu",
			"data-sidebar": "menu",
			className: cn("flex w-full min-w-0 flex-col gap-0", className),
			...props
		});
	}
	function SidebarMenuItem({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)("li", {
			"data-slot": "sidebar-menu-item",
			"data-sidebar": "menu-item",
			className: cn("group/menu-item relative", className),
			...props
		});
	}
	var sidebarMenuButtonVariants = cva("peer/menu-button group/menu-button flex w-full items-center gap-2 overflow-hidden rounded-md p-2 text-left text-sm ring-sidebar-ring outline-hidden transition-[width,height,padding] group-has-data-[sidebar=menu-action]/menu-item:pr-8 group-data-[collapsible=icon]:size-8! group-data-[collapsible=icon]:p-2! hover:bg-sidebar-accent hover:text-sidebar-accent-foreground focus-visible:ring-2 active:bg-sidebar-accent active:text-sidebar-accent-foreground disabled:pointer-events-none disabled:opacity-50 aria-disabled:pointer-events-none aria-disabled:opacity-50 data-open:hover:bg-sidebar-accent data-open:hover:text-sidebar-accent-foreground data-active:bg-sidebar-accent data-active:font-medium data-active:text-sidebar-accent-foreground [&_svg]:size-4 [&_svg]:shrink-0 [&>span:last-child]:truncate", {
		variants: {
			variant: {
				default: "hover:bg-sidebar-accent hover:text-sidebar-accent-foreground",
				outline: "bg-background shadow-[0_0_0_1px_var(--sidebar-border)] hover:bg-sidebar-accent hover:text-sidebar-accent-foreground hover:shadow-[0_0_0_1px_var(--sidebar-accent)]"
			},
			size: {
				default: "h-8 text-sm",
				sm: "h-7 text-xs",
				lg: "h-12 text-sm group-data-[collapsible=icon]:p-0!"
			}
		},
		defaultVariants: {
			variant: "default",
			size: "default"
		}
	});
	function SidebarMenuButton({ asChild = false, isActive = false, variant = "default", size = "default", tooltip, className, ...props }) {
		const Comp = asChild ? Slot.Root : "button";
		const { isMobile, state } = useSidebar();
		const button = (0, import_jsx_runtime.jsx)(Comp, {
			"data-slot": "sidebar-menu-button",
			"data-sidebar": "menu-button",
			"data-size": size,
			"data-active": isActive,
			className: cn(sidebarMenuButtonVariants({
				variant,
				size
			}), className),
			...props
		});
		if (!tooltip) return button;
		if (typeof tooltip === "string") tooltip = { children: tooltip };
		return (0, import_jsx_runtime.jsxs)(Tooltip$1, { children: [(0, import_jsx_runtime.jsx)(TooltipTrigger, {
			asChild: true,
			children: button
		}), (0, import_jsx_runtime.jsx)(TooltipContent, {
			side: "right",
			align: "center",
			hidden: state !== "collapsed" || isMobile,
			...tooltip
		})] });
	}
	function SidebarMenuBadge({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)("div", {
			"data-slot": "sidebar-menu-badge",
			"data-sidebar": "menu-badge",
			className: cn("pointer-events-none absolute right-1 flex h-5 min-w-5 items-center justify-center rounded-md px-1 text-xs font-medium text-sidebar-foreground tabular-nums select-none group-data-[collapsible=icon]:hidden peer-hover/menu-button:text-sidebar-accent-foreground peer-data-[size=default]/menu-button:top-1.5 peer-data-[size=lg]/menu-button:top-2.5 peer-data-[size=sm]/menu-button:top-1 peer-data-active/menu-button:text-sidebar-accent-foreground", className),
			...props
		});
	}
	// src/lib/needs.ts
	function needAction(n) {
		return {
			approvals: "Review",
			incidents: "Open incident",
			tasks: "Open task",
			health: "Check",
			automation: "Check"
		}[n.target.page] ?? "Open";
	}
	function useOpenNeed() {
		const { go, open } = useDesk();
		return (n) => {
			if (n.target.page === "tasks" && n.target.key) {
				open({
					kind: "task",
					key: n.target.key
				});
				return;
			}
			go(n.target.page === "overview" ? "health" : n.target.page);
		};
	}
	// src/components/command-composer.tsx
	var EXAMPLE = "Investigate why Seerxo activation dropped and recommend two fixes";
	function CommandComposer() {
		const d = useData();
		const { command, sent, compose, open } = useDesk();
		const { draft, setDraft, takeFocus, focusTick } = useDraft();
		const [busy, setBusy] = (0, import__desk_react.useState)(false);
		const area = (0, import__desk_react.useRef)(null);
		(0, import__desk_react.useEffect)(() => {
			const el = area.current;
			if (!el || !takeFocus()) return;
			const id = requestAnimationFrame(() => {
				el.focus();
				el.setSelectionRange(el.value.length, el.value.length);
			});
			return () => cancelAnimationFrame(id);
		}, [focusTick, takeFocus]);
		const text = draft.trim();
		const send = async () => {
			if (busy || text.length < 3) return;
			const raw = draft;
			setBusy(true);
			const c = await command({
				text,
				agent: "ceo",
				priority: "P2"
			});
			setBusy(false);
			if (c) setDraft((cur) => draftAfterSend(cur, raw));
			area.current?.focus();
		};
		const status = (key) => d.tasks.find((t) => t.key === key)?.status;
		return (0, import_jsx_runtime.jsxs)("section", {
			"aria-label": "Instruct the CEO",
			className: "grid gap-3",
			children: [(0, import_jsx_runtime.jsxs)("form", {
				className: "panel grid gap-2 p-3 focus-within:border-ring focus-within:ring-2 focus-within:ring-ring/30 sm:p-4",
				onSubmit: (e) => {
					e.preventDefault();
					send();
				},
				children: [
					(0, import_jsx_runtime.jsx)("label", {
						htmlFor: "ceo-command",
						className: "sr-only",
						children: "What should the company do?"
					}),
					(0, import_jsx_runtime.jsx)("textarea", {
						id: "ceo-command",
						ref: area,
						value: draft,
						onChange: (e) => setDraft(e.target.value),
						rows: 2,
						maxLength: 2e3,
						placeholder: `Tell the CEO what you want done, e.g. “${EXAMPLE}”`,
						onKeyDown: (e) => {
							if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
								e.preventDefault();
								send();
							}
						},
						className: "min-h-[4.5rem] w-full resize-none sm:min-h-14 bg-transparent text-[15px] leading-6 outline-none placeholder:text-muted-foreground/80"
					}),
					(0, import_jsx_runtime.jsxs)("div", {
						className: "flex flex-wrap items-center justify-between gap-2",
						children: [(0, import_jsx_runtime.jsx)("span", {
							className: "text-xs text-muted-foreground",
							children: d.control.agents_paused ? (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: ["Recorded as a READY task for the CEO. ", (0, import_jsx_runtime.jsx)("span", {
								className: "text-warning",
								children: "Agents are paused: it waits until you resume them."
							})] }) : "Recorded as a READY task for the CEO. Nothing runs until an agent picks it up."
						}), (0, import_jsx_runtime.jsxs)("span", {
							className: "flex items-center gap-1.5",
							children: [(0, import_jsx_runtime.jsxs)(Button, {
								type: "button",
								variant: "ghost",
								size: "sm",
								className: "h-9 text-muted-foreground",
								disabled: busy,
								onClick: () => compose(true, draft),
								children: [(0, import_jsx_runtime.jsx)(SlidersHorizontal, {}), "More options"]
							}), (0, import_jsx_runtime.jsxs)(Button, {
								type: "submit",
								size: "sm",
								className: "h-9",
								disabled: busy || text.length < 3,
								"aria-label": "Send to the CEO",
								children: [
									busy ? (0, import_jsx_runtime.jsx)(LoaderCircle, { className: "animate-spin" }) : (0, import_jsx_runtime.jsx)(ArrowUp, {}),
									"Send",
									(0, import_jsx_runtime.jsx)("kbd", {
										className: "ml-1 hidden text-[10px] opacity-70 sm:inline",
										children: "⌘↵"
									})
								]
							})]
						})]
					})
				]
			}), sent.length > 0 && (0, import_jsx_runtime.jsx)("ul", {
				"aria-label": "What you asked for",
				className: "grid gap-1",
				children: sent.slice(0, 3).map((c) => (0, import_jsx_runtime.jsx)("li", { children: (0, import_jsx_runtime.jsxs)("button", {
					type: "button",
					onClick: () => open({
						kind: "task",
						key: c.key
					}),
					className: "flex w-full min-w-0 items-center gap-3 rounded-lg px-2 py-1.5 text-left text-[13px] transition-colors hover:bg-muted/50 focus-visible:outline-2 focus-visible:outline-ring",
					children: [
						(0, import_jsx_runtime.jsx)("span", {
							className: "min-w-0 flex-1 truncate",
							children: c.text
						}),
						(0, import_jsx_runtime.jsx)("span", {
							className: "shrink-0 font-mono text-[11px] text-muted-foreground",
							children: c.key
						}),
						(0, import_jsx_runtime.jsx)(CommandTrack, {
							l: commandLifecycle(status(c.key), true),
							compact: true
						})
					]
				}) }, c.key))
			})]
		});
	}
	// src/lib/needs-pure.ts
	function retryEventId(n) {
		if (n.kind !== "SECURITY" || n.target.page !== "activity") return null;
		const m = /^event (\d+) · /.exec(n.evidence);
		return m ? Number(m[1]) : null;
	}
	// src/pages/overview.tsx
	var NEED_TONE = {
		critical: "danger",
		warning: "warning",
		info: "info"
	};
	var GROUP_TONE = Object.fromEntries(GROUPS.map((g) => [g.key, g.tone]));
	var LinkButton = ({ children, onClick }) => (0, import_jsx_runtime.jsxs)("button", {
		type: "button",
		onClick,
		className: "inline-flex min-h-7 items-center gap-1 text-xs text-muted-foreground transition-colors hover:text-foreground",
		children: [children, (0, import_jsx_runtime.jsx)(ArrowRight, { className: "size-3" })]
	});
	function Header({ op }) {
		const { go, reload } = useDesk();
		const act = () => {
			const t = op.primary.target;
			if (t === "brief") document.getElementById("ceo-command")?.focus();
			else if (t.page === "refresh") reload();
			else go(t.page, t.key);
		};
		return (0, import_jsx_runtime.jsxs)("header", {
			"aria-labelledby": "operating-state",
			className: "flex min-w-0 flex-wrap items-center justify-between gap-x-8 gap-y-3",
			children: [(0, import_jsx_runtime.jsxs)("h1", {
				id: "operating-state",
				className: "flex min-w-0 items-center gap-3 text-[26px] leading-9 font-semibold tracking-[-0.045em] sm:text-[30px]",
				children: [(0, import_jsx_runtime.jsx)(Dot, {
					tone: op.tone,
					className: "size-2.5"
				}), op.headline]
			}), (0, import_jsx_runtime.jsxs)("div", {
				className: "flex flex-wrap items-center gap-2",
				children: [(0, import_jsx_runtime.jsxs)(Button, {
					size: "lg",
					className: "h-10 px-4",
					onClick: act,
					children: [op.primary.label, (0, import_jsx_runtime.jsx)(ArrowRight, {})]
				}), (0, import_jsx_runtime.jsx)(AgentsSwitch, {
					className: "px-3.5",
					iconOnPhone: true
				})]
			})]
		});
	}
	var SHOW = 3;
	function NeedsPreview() {
		const d = useData();
		const { go } = useDesk();
		const openNeed = useOpenNeed();
		const needs = d.needs_you;
		if (!Array.isArray(needs) || !needs.length) return null;
		return (0, import_jsx_runtime.jsx)(Panel, {
			title: "Needs you",
			count: needs.length,
			action: (0, import_jsx_runtime.jsx)(LinkButton, {
				onClick: () => go("approvals"),
				children: "See all"
			}),
			children: needs.slice(0, SHOW).map((n, i) => {
				const a = n.kind === "APPROVAL" && n.target.page === "approvals" ? d.approvals.find((x) => x.key === n.target.key) : void 0;
				const retry = retryEventId(n);
				const row = (0, import_jsx_runtime.jsx)(PanelRow, {
					onClick: () => openNeed(n),
					lead: (0, import_jsx_runtime.jsx)(Dot, { tone: NEED_TONE[n.level] ?? "info" }),
					className: "items-center py-2.5",
					title: n.title,
					trail: a || retry !== null ? void 0 : (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [(0, import_jsx_runtime.jsx)("span", {
						className: "font-medium text-foreground",
						children: needAction(n)
					}), (0, import_jsx_runtime.jsx)(ChevronRight, { className: "size-4 text-muted-foreground/50 max-sm:hidden" })] })
				}, `${n.kind}-${i}`);
				if (!a && retry === null) return row;
				return (0, import_jsx_runtime.jsxs)("div", {
					className: "flex items-center gap-x-2 pr-3 max-sm:flex-wrap max-sm:pb-2.5 max-sm:pl-7",
					children: [(0, import_jsx_runtime.jsx)("div", {
						className: "min-w-0 flex-1 max-sm:-ml-7 max-sm:basis-[calc(100%+1.75rem)]",
						children: row
					}), a ? (0, import_jsx_runtime.jsx)(ApprovalDecision, {
						a,
						compact: true
					}) : (0, import_jsx_runtime.jsx)(RetryDelivery, {
						eventId: retry,
						compact: true
					})]
				}, `${n.kind}-${a?.key ?? retry}-${i}`);
			})
		});
	}
	var ORDER = [
		"attention",
		"running",
		"review",
		"next",
		"waiting"
	];
	function WorkInProgress() {
		const d = useData();
		const { open, go } = useDesk();
		const changes = useChanges();
		const paused = d.control.agents_paused;
		const active = d.tasks.filter((t) => ORDER.includes(groupOf(t.status))).sort((a, b) => ORDER.indexOf(groupOf(a.status)) - ORDER.indexOf(groupOf(b.status)) || a.priority.localeCompare(b.priority) || b.updated_at.localeCompare(a.updated_at));
		return (0, import_jsx_runtime.jsx)(Panel, {
			title: "Work in progress",
			count: active.length || void 0,
			action: (0, import_jsx_runtime.jsx)(LinkButton, {
				onClick: () => go("tasks"),
				children: "All work"
			}),
			children: active.length ? active.slice(0, 5).map((t) => {
				const g = groupOf(t.status);
				const c = changes[`task:${t.key}`];
				return (0, import_jsx_runtime.jsx)(PanelRow, {
					onClick: () => open({
						kind: "task",
						key: t.key
					}),
					label: `${t.title}, ${humanize(t.status)}`,
					className: cn("py-2.5", c && "desk-flash"),
					lead: (0, import_jsx_runtime.jsx)(Dot, {
						tone: GROUP_TONE[g],
						live: t.status === "IN_PROGRESS"
					}),
					title: t.title,
					meta: (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
						t.agent ? (0, import_jsx_runtime.jsx)("span", {
							className: "font-medium text-foreground/80",
							children: t.agent
						}) : "Unassigned",
						" · ",
						nextLine(t, { paused })
					] }),
					trail: (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [(0, import_jsx_runtime.jsx)(ChangeMark, {
						c,
						className: "max-sm:hidden"
					}), (0, import_jsx_runtime.jsx)(Status, {
						value: t.status,
						tone: GROUP_TONE[g]
					})] })
				}, t.key);
			}) : (0, import_jsx_runtime.jsx)(PanelEmpty, {
				title: "Nothing in progress",
				children: "Nothing is queued, running or waiting. Tell the CEO what to do above."
			})
		});
	}
	function AtAGlance() {
		const d = useData();
		const { go } = useDesk();
		const health = healthSummary(systemChecks(d, useNow("minute")));
		const r = d.revenue;
		const mrr = r ? r.mrr ?? r.month : null;
		const line = "flex min-w-0 items-center gap-2.5 rounded-lg px-3 py-2.5 text-left text-[13px] transition-colors hover:bg-muted/50 focus-visible:outline-2 focus-visible:outline-ring";
		return (0, import_jsx_runtime.jsxs)("section", {
			"aria-label": "At a glance",
			className: "grid gap-1 border-t border-border/70 pt-3 sm:grid-cols-2",
			children: [(0, import_jsx_runtime.jsxs)("button", {
				type: "button",
				onClick: () => go("health"),
				className: line,
				"aria-label": `Company health: ${health.text}. Open System status`,
				children: [
					(0, import_jsx_runtime.jsx)("span", {
						"aria-hidden": true,
						className: cn("size-1.5 shrink-0 rounded-full", DOT[health.tone])
					}),
					(0, import_jsx_runtime.jsx)("span", {
						className: "font-medium",
						children: "Company health"
					}),
					(0, import_jsx_runtime.jsx)("span", {
						className: "min-w-0 flex-1 truncate text-muted-foreground",
						children: health.text
					}),
					(0, import_jsx_runtime.jsx)(ChevronRight, { className: "size-4 shrink-0 text-muted-foreground/50" })
				]
			}), (0, import_jsx_runtime.jsxs)("button", {
				type: "button",
				onClick: () => go("finance"),
				className: line,
				children: [
					(0, import_jsx_runtime.jsx)("span", {
						"aria-hidden": true,
						className: cn("size-1.5 shrink-0 rounded-full", DOT[r?.freshness === "STALE" ? "warning" : mrr != null ? "success" : "neutral"])
					}),
					(0, import_jsx_runtime.jsx)("span", {
						className: "font-medium",
						children: r?.mrr != null ? "MRR" : "Revenue this month"
					}),
					(0, import_jsx_runtime.jsx)("span", {
						className: "min-w-0 flex-1 truncate text-muted-foreground",
						children: mrr != null ? (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
							(0, import_jsx_runtime.jsxs)("b", {
								className: "num font-semibold text-foreground",
								children: ["$", fmtNum(mrr)]
							}),
							" · ",
							r.source,
							" · ",
							ago(r.observed_at),
							" ago",
							r.freshness === "STALE" ? " · stale" : ""
						] }) : r === void 0 ? "Not reported by this API" : "No verified revenue source"
					}),
					(0, import_jsx_runtime.jsx)(ChevronRight, { className: "size-4 shrink-0 text-muted-foreground/50" })
				]
			})]
		});
	}
	function Overview$1() {
		const d = useData();
		const op = operating(d, {
			stale: useStale(),
			now: useNow("minute")
		});
		const needs = Array.isArray(d.needs_you) && d.needs_you.length > 0;
		return (0, import_jsx_runtime.jsxs)("div", {
			className: "grid min-w-0 grid-cols-1 gap-6 lg:gap-8",
			children: [
				(0, import_jsx_runtime.jsx)(Header, { op }),
				(0, import_jsx_runtime.jsx)(CommandComposer, {}),
				(0, import_jsx_runtime.jsxs)("div", {
					className: cn("grid min-w-0 gap-6", needs && "lg:grid-cols-2"),
					children: [needs && (0, import_jsx_runtime.jsx)(NeedsPreview, {}), (0, import_jsx_runtime.jsx)(WorkInProgress, {})]
				}),
				(0, import_jsx_runtime.jsx)(AtAGlance, {})
			]
		});
	}
	// src/lib/approvals.ts
	var plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
	var HIGH = ["HIGH", "CRITICAL"];
	function approvalSummary(d) {
		const records = d.approvals.length;
		const waitingTasks = d.tasks.filter((t) => t.status === "WAITING_APPROVAL").length;
		const needs = Array.isArray(d.needs_you) ? d.needs_you.filter((n) => !(n.kind === "APPROVAL" && n.target.page === "approvals")) : null;
		const critical = needs ? needs.filter((n) => n.level === "critical").length : null;
		const others = needs ? needs.length : null;
		const high = d.approvals.some((a) => HIGH.includes(a.risk));
		const unknown = "not reported by this API";
		return {
			records,
			waitingTasks,
			others,
			critical,
			clear: records === 0 && waitingTasks === 0 && others === 0,
			figures: [
				{
					label: "Approval records",
					value: String(records),
					tone: records && high ? "warning" : void 0,
					sub: records ? "nothing runs until you decide" : waitingTasks ? "none recorded; see tasks waiting" : "none recorded"
				},
				{
					label: "Tasks awaiting approval",
					value: String(waitingTasks),
					tone: waitingTasks ? "warning" : void 0,
					sub: waitingTasks ? `${plural(waitingTasks, "task")} stopped for your decision` : "no task is waiting"
				},
				{
					label: "Critical",
					value: critical === null ? "—" : String(critical),
					tone: critical ? "danger" : void 0,
					sub: critical === null ? unknown : critical ? "decide these first" : "none critical"
				},
				{
					label: "Other",
					value: others === null || critical === null ? "—" : String(others - critical),
					sub: others === null ? unknown : "also needs you"
				}
			]
		};
	}
	// src/pages/approvals.tsx
	var KIND = {
		SEV0: "SEV0 incident",
		SECURITY: "Security",
		SEV1: "SEV1 incident",
		STOPPED: "Stopped",
		APPROVAL: "Decision",
		BLOCKED_P0: "Blocked P0 work",
		BLOCKED_P1: "Blocked P1 work",
		PROVIDER: "Agent provider",
		OTHER: "Note"
	};
	var LEVEL = {
		critical: "danger",
		warning: "warning",
		info: "info"
	};
	function ApprovalCard({ a }) {
		const high = HIGH_RISK.includes(a.risk);
		return (0, import_jsx_runtime.jsxs)("article", {
			className: cn("panel grid content-start gap-5 p-5", high && "border-destructive/35"),
			"aria-labelledby": `apr-${a.key}`,
			children: [
				(0, import_jsx_runtime.jsxs)("header", {
					className: "grid gap-1.5",
					children: [(0, import_jsx_runtime.jsxs)("div", {
						className: "flex items-center justify-between gap-3 text-xs",
						children: [(0, import_jsx_runtime.jsxs)("span", {
							className: "font-mono text-muted-foreground",
							children: [
								a.key,
								" · requested by ",
								a.requested_by,
								" · ",
								ago(a.created_at),
								" ago"
							]
						}), (0, import_jsx_runtime.jsx)(Status, {
							value: a.risk,
							label: `${humanize(a.risk)} risk`,
							pill: true
						})]
					}), (0, import_jsx_runtime.jsx)("h3", {
						id: `apr-${a.key}`,
						className: "text-[16px] leading-snug font-semibold tracking-tight",
						children: a.action
					})]
				}),
				(0, import_jsx_runtime.jsx)(Facts, { items: [
					["Why", a.reason],
					["If approved", a.expected_effect],
					["Rollback", a.rollback || "No rollback recorded"]
				] }),
				high && (0, import_jsx_runtime.jsxs)("p", {
					className: "flex items-start gap-2 rounded-lg bg-warning/[0.07] px-3 py-2 text-xs text-warning",
					children: [
						(0, import_jsx_runtime.jsx)(ShieldAlert, { className: "mt-px size-3.5 shrink-0" }),
						"Only your verified founder sign-in can grant a ",
						a.risk.toLowerCase(),
						"-risk approval. You type its key to confirm."
					]
				}),
				(0, import_jsx_runtime.jsxs)("footer", {
					className: "grid gap-3 border-t border-border/70 pt-4 sm:flex sm:items-center sm:justify-end",
					children: [(0, import_jsx_runtime.jsx)("span", {
						className: "text-xs text-muted-foreground sm:mr-auto",
						children: "Your decision is recorded in the audit log; it does not run the action itself."
					}), (0, import_jsx_runtime.jsx)(ApprovalDecision, { a })]
				})
			]
		});
	}
	function NeedRow({ n }) {
		const openNeed = useOpenNeed();
		const retry = retryEventId(n);
		const row = (0, import_jsx_runtime.jsx)(PanelRow, {
			onClick: () => openNeed(n),
			lead: (0, import_jsx_runtime.jsx)(Dot, { tone: LEVEL[n.level] ?? "info" }),
			title: n.title,
			meta: (0, import_jsx_runtime.jsxs)("span", {
				className: "grid gap-0.5",
				children: [(0, import_jsx_runtime.jsx)("span", {
					className: "text-foreground/80",
					children: n.why
				}), (0, import_jsx_runtime.jsxs)("span", {
					className: "text-xs",
					children: [
						(0, import_jsx_runtime.jsx)("span", {
							className: cn("font-medium", n.level === "critical" ? "text-destructive" : "text-muted-foreground"),
							children: KIND[n.kind] ?? n.kind
						}),
						n.since && (0, import_jsx_runtime.jsxs)("span", {
							title: when(n.since),
							children: [" · ", ago(n.since)]
						}),
						n.evidence && (0, import_jsx_runtime.jsxs)("span", {
							className: "font-mono text-[11.5px]",
							children: [" · ", humanizeTokens(n.evidence)]
						})
					]
				})]
			}),
			trail: (0, import_jsx_runtime.jsx)("span", {
				className: "hidden h-8 items-center rounded-md border px-2.5 text-xs font-medium text-foreground sm:inline-flex",
				children: needAction(n)
			})
		});
		const change = mainChange(n.evidence);
		const base = mainBaseline(n.evidence);
		const call = mainCall(n.evidence);
		const control = retry !== null ? (0, import_jsx_runtime.jsx)(RetryDelivery, {
			eventId: retry,
			compact: true
		}, retry) : change !== null || base !== null || call !== null ? (0, import_jsx_runtime.jsx)(AnswerMainWatch, {
			change,
			base,
			call
		}, n.evidence) : null;
		if (control === null) return row;
		return (0, import_jsx_runtime.jsxs)("div", {
			className: "flex items-center gap-2 pr-3 max-sm:flex-wrap max-sm:pb-3 max-sm:pl-11",
			children: [(0, import_jsx_runtime.jsx)("div", {
				className: "min-w-0 flex-1 max-sm:-ml-11 max-sm:basis-[calc(100%+2.75rem)]",
				children: row
			}), control]
		});
	}
	function ApprovalsPage() {
		const d = useData();
		const { go } = useDesk();
		const needs = d.needs_you;
		const others = Array.isArray(needs) ? needs.filter((n) => !(n.kind === "APPROVAL" && n.target.page === "approvals")) : null;
		const sum = approvalSummary(d);
		return (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
			(0, import_jsx_runtime.jsx)(PageHeader, {
				title: "Approvals",
				description: "Your decisions, most urgent first. Opening an item never approves it."
			}),
			(0, import_jsx_runtime.jsx)(FigureStrip, {
				label: "Decisions at a glance",
				items: sum.figures.map((f) => f.label === "Tasks awaiting approval" && sum.waitingTasks ? {
					...f,
					onClick: () => go("tasks", "attention")
				} : f)
			}),
			sum.clear ? (0, import_jsx_runtime.jsx)(EmptyState, {
				icon: (0, import_jsx_runtime.jsx)(CircleCheck, {}),
				title: "Nothing needs you",
				children: "The company can continue on its own. New approvals, incidents and stuck high-priority work land here first."
			}) : (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [(0, import_jsx_runtime.jsxs)("section", {
				className: "grid gap-3",
				"aria-label": "Approvals waiting",
				children: [(0, import_jsx_runtime.jsxs)("h2", {
					className: "px-0.5 text-[15px] font-semibold tracking-tight",
					children: ["Approval records ", (0, import_jsx_runtime.jsx)("span", {
						className: "num text-[13px] font-normal text-muted-foreground",
						children: d.approvals.length
					})]
				}), d.approvals.length ? (0, import_jsx_runtime.jsx)("div", {
					className: "grid gap-4 xl:grid-cols-2",
					children: d.approvals.map((a) => (0, import_jsx_runtime.jsx)(ApprovalCard, { a }, a.key))
				}) : sum.waitingTasks ? (0, import_jsx_runtime.jsxs)("div", {
					className: "panel flex flex-wrap items-center justify-between gap-3 px-4 py-4 text-[13px]",
					children: [(0, import_jsx_runtime.jsxs)("span", {
						className: "text-muted-foreground",
						children: [(0, import_jsx_runtime.jsxs)("span", {
							className: "font-medium text-foreground",
							children: [
								"No approval record, but ",
								sum.waitingTasks === 1 ? "1 task is" : `${sum.waitingTasks} tasks are`,
								" waiting for approval."
							]
						}), " The decision is made on the task itself."]
					}), (0, import_jsx_runtime.jsx)(Button, {
						size: "sm",
						variant: "outline",
						onClick: () => go("tasks", "attention"),
						children: "Open in Work"
					})]
				}) : (0, import_jsx_runtime.jsx)("p", {
					className: "panel px-4 py-4 text-[13px] text-muted-foreground",
					children: "No approval records. High-impact work stops here for your decision."
				})]
			}), others === null ? (0, import_jsx_runtime.jsx)(Panel, {
				title: "Also needs you",
				children: (0, import_jsx_runtime.jsx)(PanelRow, {
					title: "Attention queue not reported",
					meta: "This API version does not report it. Check incidents and system status directly.",
					lead: (0, import_jsx_runtime.jsx)(Dot, { tone: "warning" })
				})
			}) : others.length > 0 && (0, import_jsx_runtime.jsx)(Panel, {
				title: "Also needs you",
				count: others.length,
				description: "Resolved where each item points; nothing here is decided by opening it",
				children: others.map((n, i) => (0, import_jsx_runtime.jsx)(NeedRow, { n }, `${n.kind}-${n.title}-${n.evidence}-${i}`))
			})] })
		] });
	}
	// src/lib/freshness.ts
	var freshOf = (m) => !m ? null : m.freshness === "VERIFIED" ? "VERIFIED" : m.freshness === "STALE" ? "STALE" : "UNKNOWN";
	var isStale = (m) => freshOf(m) === "STALE";
	var isUnverified = (m) => {
		const f = freshOf(m);
		return f !== null && f !== "VERIFIED";
	};
	var staleSuffix = (m) => ({
		STALE: " · stale",
		UNKNOWN: " · unverified",
		VERIFIED: ""
	})[freshOf(m) ?? "VERIFIED"];
	var freshLabel = (m) => staleSuffix(m).replace(/^ · /, "");
	function dataState(u) {
		const total = u.metrics.length;
		const stale = u.metrics.filter(isStale).length;
		const unknown = u.metrics.filter((m) => freshOf(m) === "UNKNOWN").length;
		return {
			state: total === 0 ? "NONE" : stale + unknown === 0 ? "CURRENT" : stale === total ? "STALE" : unknown === total ? "UNKNOWN" : "PARTIAL",
			total,
			stale,
			unknown
		};
	}
	function dataSummary(u) {
		const { state, total, stale, unknown } = dataState(u);
		if (state === "NONE") return "No metrics reported";
		if (state === "CURRENT") return `${total} series current`;
		if (state === "STALE") return `All ${total} series stale`;
		if (state === "UNKNOWN") return `Freshness unknown for all ${total} series`;
		if (unknown === 0) return `${stale} of ${total} series stale`;
		return `${[stale && `${stale} stale`, `${unknown} unknown`].filter(Boolean).join(", ")} of ${total} series`;
	}
	// src/lib/rows.ts
	function layout(cols) {
		return {
			table: cols.map((c) => c.head),
			card: cols.filter((c) => c.mobile !== "hide").map((c) => c.head)
		};
	}
	var rightAligned = (c, isAside = false) => isAside || /(^|\s)text-right(\s|$)/.test(c.className ?? "");
	function order(cols, aside, asideFirst = false) {
		return !aside ? [...cols] : asideFirst ? [aside, ...cols] : [...cols, aside];
	}
	// src/components/ui/table.tsx
	function Table({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)("div", {
			"data-slot": "table-container",
			className: "relative w-full overflow-x-auto rounded-xl border bg-card",
			children: (0, import_jsx_runtime.jsx)("table", {
				"data-slot": "table",
				className: cn("w-full caption-bottom text-sm", className),
				...props
			})
		});
	}
	function TableHeader({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)("thead", {
			"data-slot": "table-header",
			className: cn("[&_tr]:border-b [&_tr]:hover:bg-transparent", className),
			...props
		});
	}
	function TableBody({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)("tbody", {
			"data-slot": "table-body",
			className: cn("[&_tr:last-child]:border-0", className),
			...props
		});
	}
	function TableRow({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)("tr", {
			"data-slot": "table-row",
			className: cn("border-b border-border/60 transition-colors duration-150 hover:bg-muted/40 has-aria-expanded:bg-muted/50 data-[state=selected]:bg-muted", className),
			...props
		});
	}
	function TableHead({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)("th", {
			"data-slot": "table-head",
			className: cn("h-8 px-3 text-left align-middle text-xs font-normal whitespace-nowrap text-muted-foreground first:pl-2 last:pr-2 [&:has([role=checkbox])]:pr-0", className),
			...props
		});
	}
	function TableCell({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)("td", {
			"data-slot": "table-cell",
			className: cn("px-3 py-2.5 align-middle whitespace-nowrap first:pl-2 last:pr-2 [&:has([role=checkbox])]:pr-0", className),
			...props
		});
	}
	// src/components/data-rows.tsx
	function DataRows({ label, rows, rowKey, titleHead = "", title, desc, cols = [], aside, asideFirst, headless, descColumn, onRowClick }) {
		const all = order(cols, aside, asideFirst);
		const { card } = layout(all);
		const act = onRowClick;
		return (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [(0, import_jsx_runtime.jsx)("div", {
			className: "max-lg:hidden",
			role: "region",
			"aria-label": label,
			children: (0, import_jsx_runtime.jsxs)(Table, { children: [!headless && (0, import_jsx_runtime.jsx)(TableHeader, { children: (0, import_jsx_runtime.jsxs)(TableRow, { children: [
				(0, import_jsx_runtime.jsx)(TableHead, { children: titleHead }),
				descColumn && (0, import_jsx_runtime.jsx)(TableHead, {}),
				all.map((c) => (0, import_jsx_runtime.jsx)(TableHead, {
					className: rightAligned(c, c === aside && !asideFirst) ? "text-right" : void 0,
					children: c.head
				}, c.head))
			] }) }), (0, import_jsx_runtime.jsx)(TableBody, { children: rows.map((r) => (0, import_jsx_runtime.jsxs)(TableRow, {
				className: act ? "cursor-pointer focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring" : void 0,
				onClick: act && (() => act(r)),
				tabIndex: act ? 0 : void 0,
				onKeyDown: act && ((e) => {
					if (e.key === "Enter" || e.key === " ") {
						e.preventDefault();
						act(r);
					}
				}),
				children: [descColumn ? (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [(0, import_jsx_runtime.jsx)(TableCell, {
					className: "font-medium whitespace-normal [overflow-wrap:anywhere]",
					children: title(r)
				}), (0, import_jsx_runtime.jsx)(TableCell, {
					className: "text-sm whitespace-normal text-muted-foreground",
					children: desc?.(r)
				})] }) : (0, import_jsx_runtime.jsx)(TableCell, {
					className: "whitespace-normal [overflow-wrap:anywhere]",
					children: (0, import_jsx_runtime.jsxs)("div", {
						className: "grid gap-0.5",
						children: [(0, import_jsx_runtime.jsx)("span", {
							className: "font-medium",
							children: title(r)
						}), desc && (0, import_jsx_runtime.jsx)("span", {
							className: "text-xs text-muted-foreground",
							children: desc(r)
						})]
					})
				}), all.map((c) => (0, import_jsx_runtime.jsx)(TableCell, {
					className: cn("whitespace-normal [overflow-wrap:anywhere]", c === aside && !asideFirst && "text-right", c.className),
					children: c.cell(r)
				}, c.head))]
			}, rowKey(r))) })] })
		}), (0, import_jsx_runtime.jsx)("ul", {
			"aria-label": label,
			className: "grid grid-cols-1 divide-y-0 gap-2 lg:hidden",
			children: rows.map((r) => (0, import_jsx_runtime.jsxs)("li", {
				className: "surface-panel grid gap-2.5 p-3.5 sm:p-4",
				children: [
					(0, import_jsx_runtime.jsxs)("div", {
						className: "flex flex-wrap items-start justify-between gap-x-3 gap-y-0.5",
						children: [act ? (0, import_jsx_runtime.jsx)("button", {
							type: "button",
							onClick: () => act(r),
							className: "min-w-0 text-left font-medium [overflow-wrap:anywhere] underline-offset-2 hover:underline focus-visible:underline focus-visible:ring-2 focus-visible:ring-ring/60 focus-visible:outline-none rounded-sm",
							children: title(r)
						}) : (0, import_jsx_runtime.jsx)("span", {
							className: "min-w-0 font-medium [overflow-wrap:anywhere]",
							children: title(r)
						}), aside && (0, import_jsx_runtime.jsx)("span", {
							className: "ml-auto max-w-full text-right text-sm [overflow-wrap:anywhere]",
							children: aside.cell(r)
						})]
					}),
					desc && (0, import_jsx_runtime.jsx)("p", {
						className: "text-xs [overflow-wrap:anywhere] text-muted-foreground",
						children: desc(r)
					}),
					(0, import_jsx_runtime.jsx)("dl", {
						className: "grid grid-cols-[minmax(0,auto)_minmax(0,1fr)] gap-x-4 gap-y-0.5 text-sm",
						children: cols.filter((c) => card.includes(c.head)).map((c) => (0, import_jsx_runtime.jsxs)("div", {
							className: "col-span-2 grid grid-cols-subgrid items-baseline",
							children: [(0, import_jsx_runtime.jsx)("dt", {
								className: "text-xs text-muted-foreground",
								children: c.head
							}), (0, import_jsx_runtime.jsx)("dd", {
								className: "num min-w-0 text-right [overflow-wrap:anywhere]",
								children: c.cell(r)
							})]
						}, c.head))
					})
				]
			}, rowKey(r)))
		})] });
	}
	// src/pages/finance.tsx
	var money = (v) => v == null ? "—" : usd(v);
	function Stat({ label, value, sub, warn }) {
		return (0, import_jsx_runtime.jsxs)("div", {
			className: "grid content-start gap-1 bg-card px-4 py-3.5",
			children: [
				(0, import_jsx_runtime.jsx)("span", {
					className: "eyebrow",
					children: label
				}),
				(0, import_jsx_runtime.jsx)("span", {
					className: cn("num text-2xl leading-8 font-semibold tracking-[-0.035em]", warn && "text-warning"),
					children: value
				}),
				sub && (0, import_jsx_runtime.jsx)("span", {
					className: "truncate text-xs text-muted-foreground",
					children: sub
				})
			]
		});
	}
	function Revenue() {
		const d = useData();
		const r = d.revenue;
		if (r === void 0) return (0, import_jsx_runtime.jsx)(Calm, {
			status: (0, import_jsx_runtime.jsx)(Status, { value: "UNKNOWN" }),
			title: "Revenue unavailable",
			children: "This API version does not report it."
		});
		if (r === null) return (0, import_jsx_runtime.jsx)(Calm, {
			title: "No verified revenue source",
			children: "No value is shown until a source reports with provenance."
		});
		const seerxo = d.portfolio?.find((u) => u.key === "seerxo");
		const seen = (metric, window = "") => reading(seerxo, metric, window);
		const count = (metric, window = "") => seen(metric, window)?.value;
		const age = (metric, window = "") => {
			const x = seen(metric, window);
			return x ? (0, import_jsx_runtime.jsxs)("span", {
				title: when(x.observed_at),
				children: [
					ago(x.observed_at),
					" ago",
					staleSuffix(x)
				]
			}) : void 0;
		};
		const countStale = (metric, window = "") => isUnverified(seen(metric, window));
		const stale = (key) => r.series?.[key]?.freshness === "STALE" || r.series === void 0 && r.freshness === "STALE";
		const anyStale = r.freshness === "STALE";
		return (0, import_jsx_runtime.jsxs)("div", {
			className: "grid gap-2",
			children: [(0, import_jsx_runtime.jsxs)("div", {
				className: "grid grid-cols-2 gap-px overflow-hidden rounded-xl border bg-border sm:grid-cols-4",
				children: [
					(0, import_jsx_runtime.jsx)(Stat, {
						label: "All time",
						value: money(r.total),
						sub: age("revenue", "all_time"),
						warn: stale("total")
					}),
					(0, import_jsx_runtime.jsx)(Stat, {
						label: "This month",
						value: money(r.month),
						sub: age("revenue", "mtd"),
						warn: stale("month")
					}),
					(0, import_jsx_runtime.jsx)(Stat, {
						label: "Today",
						value: money(r.today),
						sub: age("revenue", "today"),
						warn: stale("today")
					}),
					(0, import_jsx_runtime.jsx)(Stat, {
						label: "MRR",
						value: money(r.mrr),
						sub: age("mrr"),
						warn: stale("mrr")
					}),
					(0, import_jsx_runtime.jsx)(Stat, {
						label: "Active subscriptions",
						value: count("active_subscriptions") ?? "—",
						sub: age("active_subscriptions"),
						warn: countStale("active_subscriptions")
					}),
					(0, import_jsx_runtime.jsx)(Stat, {
						label: "New this month",
						value: count("new_subscriptions", "mtd") ?? "—",
						sub: age("new_subscriptions", "mtd"),
						warn: countStale("new_subscriptions", "mtd")
					}),
					(0, import_jsx_runtime.jsx)(Stat, {
						label: "Cancelled this month",
						value: count("cancellations", "mtd") ?? "—",
						sub: age("cancellations", "mtd"),
						warn: countStale("cancellations", "mtd")
					}),
					(0, import_jsx_runtime.jsx)(Stat, {
						label: "Source",
						value: (0, import_jsx_runtime.jsx)("span", {
							className: "text-sm font-medium",
							children: r.source
						}),
						sub: (0, import_jsx_runtime.jsxs)("span", {
							className: cn(anyStale && "text-warning"),
							children: [anyStale && "partly stale · ", "read-only · hourly"]
						})
					})
				]
			}), (0, import_jsx_runtime.jsxs)("p", {
				className: "text-xs text-muted-foreground",
				children: [
					"Seerxo via Polar, read-only, hourly. Amounts in ",
					r.unit ?? "the source currency",
					". \"—\" means the source did not report that value."
				]
			})]
		});
	}
	function ByUnit() {
		const d = useData();
		const { go } = useDesk();
		const units = d.portfolio ?? [];
		if (!units.length) return (0, import_jsx_runtime.jsx)(Calm, {
			title: "No business units recorded",
			children: "Units appear once the company records them. Nothing is estimated while none are recorded."
		});
		const money = (m, empty) => !m ? empty : (0, import_jsx_runtime.jsxs)("span", {
			className: cn(isUnverified(m) && "text-warning"),
			children: [usd(m.value), isUnverified(m) && (0, import_jsx_runtime.jsxs)("span", {
				className: "block text-xs",
				children: [
					freshLabel(m),
					" · ",
					ago(m.observed_at),
					" ago"
				]
			})]
		});
		const quiet = (u) => u.status !== "ACTIVE" && !reading(u, "revenue", "all_time") && !reading(u, "mrr");
		const table = (rows, label) => (0, import_jsx_runtime.jsx)(DataRows, {
			label,
			rows,
			rowKey: (u) => u.key,
			titleHead: "Business unit",
			title: (u) => u.name,
			onRowClick: (u) => go("project", u.key),
			cols: [
				{
					head: "Status",
					cell: (u) => (0, import_jsx_runtime.jsx)(Status, { value: u.status })
				},
				{
					head: "Revenue (all time)",
					className: "num text-right",
					cell: (u) => money(reading(u, "revenue", "all_time"), (0, import_jsx_runtime.jsx)(Muted, { children: u.metrics.length ? "No revenue reported" : "Nothing reported" }))
				},
				{
					head: "MRR",
					className: "num text-right",
					cell: (u) => money(reading(u, "mrr"), (0, import_jsx_runtime.jsx)(Muted, { children: "—" }))
				},
				{
					head: "Signal",
					className: "text-sm",
					cell: (u) => {
						const mrr = reading(u, "mrr");
						return reading(u, "revenue", "all_time") || mrr ? (0, import_jsx_runtime.jsxs)("span", { children: [
							(mrr?.value ?? 0) > 0 ? "Recurring revenue" : "Revenue source connected",
							" ",
							(0, import_jsx_runtime.jsxs)(Muted, { children: ["· ", REVENUE_SOURCE] })
						] }) : (0, import_jsx_runtime.jsx)(Muted, { children: u.status === "ACTIVE" ? "Unknown: no revenue source connected" : humanize(u.status) });
					}
				}
			]
		});
		const rest = units.filter(quiet);
		return (0, import_jsx_runtime.jsxs)("div", {
			className: "grid min-w-0 gap-3",
			children: [table(units.filter((u) => !quiet(u)), "Revenue by business unit"), rest.length > 0 && (0, import_jsx_runtime.jsx)(Expandable, {
				summary: (0, import_jsx_runtime.jsxs)("span", {
					className: "text-[13px]",
					children: [(0, import_jsx_runtime.jsxs)("span", {
						className: "font-medium",
						children: [
							rest.length,
							" more ",
							rest.length === 1 ? "unit" : "units"
						]
					}), (0, import_jsx_runtime.jsxs)(Muted, { children: [
						" · ",
						[...new Set(rest.map((u) => humanize(u.status).toLowerCase()))].join(", "),
						" · nothing reported"
					] })]
				}),
				children: table(rest, "Inactive business units")
			})]
		});
	}
	function Costs() {
		const c = useData().costs;
		if (!c) return (0, import_jsx_runtime.jsx)(Calm, {
			status: (0, import_jsx_runtime.jsx)(Status, { value: "UNKNOWN" }),
			title: "Cost policy unavailable",
			children: "This API version does not report it."
		});
		return (0, import_jsx_runtime.jsxs)("div", {
			className: "grid gap-3",
			children: [
				(0, import_jsx_runtime.jsxs)("div", {
					className: "flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm",
					children: [
						(0, import_jsx_runtime.jsx)(Muted, { children: "New spend created by agents" }),
						(0, import_jsx_runtime.jsx)("b", {
							className: cn("num text-base", c.new_autonomous_spend_usd > 0 && "text-destructive"),
							children: usd(c.new_autonomous_spend_usd)
						}),
						(0, import_jsx_runtime.jsx)(Muted, {
							className: "text-xs",
							children: "must stay $0.00: agents never create, raise or repurpose a cost"
						})
					]
				}),
				(0, import_jsx_runtime.jsx)(DataRows, {
					label: "Cost items",
					rows: c.items,
					rowKey: (i) => i.key,
					titleHead: "Item",
					title: (i) => humanize(i.key),
					cols: [{
						head: "Class",
						className: "text-sm",
						cell: (i) => humanize(i.class)
					}, {
						head: "Note",
						className: "text-sm whitespace-normal text-muted-foreground",
						cell: (i) => i.note ?? i.purpose ?? "—"
					}]
				}),
				(0, import_jsx_runtime.jsx)("p", {
					className: "text-xs text-muted-foreground",
					children: "Amounts are not recorded in Company OS, so no profit figure is shown. Classes come from agents/cost_policy.yaml."
				})
			]
		});
	}
	function FinancePage() {
		return (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
			(0, import_jsx_runtime.jsx)(PageHeader, {
				title: pageTitle("finance"),
				description: "Revenue and costs, each with its source."
			}),
			(0, import_jsx_runtime.jsx)(Section$1, {
				title: "Revenue",
				children: (0, import_jsx_runtime.jsx)(Revenue, {})
			}),
			(0, import_jsx_runtime.jsx)(Section$1, {
				title: "By business unit",
				children: (0, import_jsx_runtime.jsx)(ByUnit, {})
			}),
			(0, import_jsx_runtime.jsx)(Section$1, {
				title: "Costs",
				children: (0, import_jsx_runtime.jsx)(Costs, {})
			})
		] });
	}
	// src/lib/watchdog.ts
	function watchdogView(h) {
		const list = h.watchdog_conditions;
		if (!Array.isArray(list)) return {
			reported: false,
			count: "Not reported",
			empty: "This API version does not report watchdog conditions, so none can be shown as clear."
		};
		const total = h.watchdog_conditions_total ?? list.length;
		return {
			reported: true,
			count: h.watchdog_conditions_truncated ? `${list.length} of ${total} · truncated` : String(total),
			empty: "No active watchdog condition is recorded."
		};
	}
	// src/lib/event-groups.ts
	var SEV_RANK = {
		CRITICAL: 0,
		HIGH: 1,
		MEDIUM: 2
	};
	function groupEvents(events) {
		const groups = new Map();
		for (const e of events) {
			const key = [
				e.type,
				e.source,
				e.severity,
				e.title,
				e.task ?? ""
			].join("\0");
			const g = groups.get(key);
			if (!g) {
				groups.set(key, {
					key,
					latest: e,
					count: 1,
					first: e.at,
					last: e.at
				});
				continue;
			}
			g.count++;
			if (e.at > g.last) {
				g.last = e.at;
				g.latest = e;
			}
			if (e.at < g.first) g.first = e.at;
		}
		return [...groups.values()].sort((a, b) => (SEV_RANK[a.latest.severity] ?? 3) - (SEV_RANK[b.latest.severity] ?? 3) || b.last.localeCompare(a.last));
	}
	var hasRepeats = (events) => groupEvents(events).length < events.length;
	// src/lib/pwa.ts
	var serviceWorker = "serviceWorker" in navigator && window.isSecureContext ? navigator.serviceWorker.register("/sw.js", {
		scope: "/",
		updateViaCache: "none"
	}) : null;
	if (serviceWorker) serviceWorker.then((registration) => {
		document.addEventListener("visibilitychange", () => {
			if (!document.hidden) registration.update();
		});
	}).catch(() => {});
	var installed = () => window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
	// src/pages/system.tsx
	var dayKey = (iso) => new Date(iso).toDateString();
	var dayLabel = (iso) => {
		const d = new Date(iso), today = new Date(), y = new Date(Date.now() - 864e5);
		return d.toDateString() === today.toDateString() ? "Today" : d.toDateString() === y.toDateString() ? "Yesterday" : d.toLocaleDateString([], {
			weekday: "short",
			month: "short",
			day: "numeric"
		});
	};
	function EventList({ events, grouped, onTask }) {
		const changes = useChanges();
		if (!events.length) return (0, import_jsx_runtime.jsx)(Calm, {
			title: "No activity recorded",
			children: "Events appear as the system does real work."
		});
		return (0, import_jsx_runtime.jsx)("ol", {
			className: "grid grid-cols-1",
			children: events.map((e, i) => (0, import_jsx_runtime.jsxs)("li", {
				className: "grid",
				children: [grouped && (i === 0 || dayKey(events[i - 1].at) !== dayKey(e.at)) && (0, import_jsx_runtime.jsx)("span", {
					className: "pt-4 pb-1 text-xs font-medium text-muted-foreground first:pt-0",
					children: dayLabel(e.at)
				}), (0, import_jsx_runtime.jsxs)("div", {
					className: cn("grid grid-cols-[48px_10px_minmax(0,1fr)] items-baseline gap-x-3 rounded-md py-1.5", changes[`event:${e.id}`] && "desk-flash"),
					children: [
						(0, import_jsx_runtime.jsx)("span", {
							className: "num text-xs text-muted-foreground",
							children: new Date(e.at).toLocaleTimeString([], {
								hour: "2-digit",
								minute: "2-digit",
								hour12: false
							})
						}),
						(0, import_jsx_runtime.jsx)("span", { className: cn("size-1.5 translate-y-[-1px] self-center rounded-full", ["CRITICAL", "HIGH"].includes(e.severity) ? "bg-destructive" : e.severity === "MEDIUM" ? "bg-warning" : "bg-muted-foreground/40") }),
						(0, import_jsx_runtime.jsxs)("div", {
							className: "min-w-0",
							children: [
								(0, import_jsx_runtime.jsxs)("div", {
									className: "text-sm leading-snug [overflow-wrap:anywhere]",
									children: [
										e.title,
										" ",
										(0, import_jsx_runtime.jsx)(ChangeMark, {
											c: changes[`event:${e.id}`],
											className: "align-[1px]"
										})
									]
								}),
								(0, import_jsx_runtime.jsxs)("div", {
									className: "text-xs text-muted-foreground [overflow-wrap:anywhere]",
									children: [e.source, e.task && (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [" · ", onTask ? (0, import_jsx_runtime.jsx)("button", {
										type: "button",
										onClick: () => onTask(e.task),
										className: "rounded-sm font-mono underline-offset-2 hover:text-foreground hover:underline focus-visible:ring-2 focus-visible:ring-ring/60 focus-visible:outline-none",
										children: e.task
									}) : (0, import_jsx_runtime.jsx)("span", {
										className: "font-mono",
										children: e.task
									})] })]
								}),
								e.type === "MAIN_UNEXPECTED_CHANGE" && e.detail && (0, import_jsx_runtime.jsx)("div", {
									className: "mt-1 text-xs text-muted-foreground [overflow-wrap:anywhere]",
									children: e.detail
								}),
								e.latest_observation && (0, import_jsx_runtime.jsxs)("div", {
									className: "mt-1 text-xs text-muted-foreground [overflow-wrap:anywhere]",
									children: [
										"Latest observation · ",
										e.latest_observation.title,
										": ",
										e.latest_observation.detail
									]
								})
							]
						})
					]
				})]
			}, e.id))
		});
	}
	var SEV = {
		high: ["CRITICAL", "HIGH"],
		medium: ["MEDIUM"]
	};
	var sevOf = (e) => SEV.high.includes(e.severity) ? "high" : SEV.medium.includes(e.severity) ? "medium" : "other";
	function ActivityPage() {
		const d = useData();
		const { open } = useDesk();
		const [sev, setSev] = (0, import__desk_react.useState)("all");
		const [source, setSource] = (0, import__desk_react.useState)("all");
		const [q, setQ] = (0, import__desk_react.useState)("");
		const [view, setView] = (0, import__desk_react.useState)(null);
		const events = d.activity;
		const sources = [...new Set(events.map((e) => e.source))].sort();
		const n = (f) => f === "all" ? events.length : events.filter((e) => sevOf(e) === f).length;
		const shown = events.filter((e) => (sev === "all" || sevOf(e) === sev) && (source === "all" || e.source === source) && (!q || `${e.title} ${e.type} ${e.task ?? ""} ${e.detail ?? ""}`.toLowerCase().includes(q.toLowerCase())));
		const filtered = sev !== "all" || source !== "all" || q !== "";
		const groups = groupEvents(shown);
		const changes = useChanges();
		const mode = view ?? (hasRepeats(events) ? "grouped" : "timeline");
		return (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
			(0, import_jsx_runtime.jsx)(PageHeader, {
				title: "Activity",
				description: "Recent recorded events, newest first. Older history is not paged here."
			}),
			events.length > 0 && (0, import_jsx_runtime.jsx)(FigureStrip, {
				label: "Activity at a glance",
				items: [
					{
						label: "Recent events",
						value: String(events.length),
						sub: `newest ${ago(events.reduce((m, e) => e.at > m ? e.at : m, events[0].at))} ago`
					},
					{
						label: "High or critical",
						value: String(n("high")),
						tone: n("high") ? "danger" : void 0,
						sub: n("high") ? "worth a look" : "none recorded",
						onClick: () => setSev("high")
					},
					{
						label: "Medium",
						value: String(n("medium")),
						tone: n("medium") ? "warning" : void 0,
						sub: "degraded or slow",
						onClick: () => setSev("medium")
					},
					{
						label: "Sources",
						value: String(sources.length),
						sub: sources.slice(0, 3).join(", ") + (sources.length > 3 ? "…" : "")
					}
				]
			}),
			events.length > 0 && (0, import_jsx_runtime.jsxs)("div", {
				className: "grid gap-2 sm:grid-cols-[auto_minmax(0,1fr)_200px] sm:items-center",
				children: [
					(0, import_jsx_runtime.jsx)("nav", {
						"aria-label": "Filter by severity",
						className: "task-filters-scroll -mx-1 flex flex-nowrap gap-1 px-1",
						children: [
							"all",
							"high",
							"medium",
							"other"
						].map((f) => (0, import_jsx_runtime.jsxs)("button", {
							type: "button",
							"aria-current": sev === f ? "true" : void 0,
							onClick: () => setSev(f),
							className: cn("inline-flex h-9 shrink-0 items-center gap-1.5 rounded-full border px-3.5 text-[13px] transition-colors duration-150", sev === f ? "border-foreground/15 bg-foreground text-background" : "border-border bg-card text-muted-foreground hover:text-foreground", !n(f) && sev !== f && "border-dashed"),
							children: [{
								all: "All",
								high: "High+",
								medium: "Medium",
								other: "Other"
							}[f], (0, import_jsx_runtime.jsx)("span", {
								className: cn("num text-xs", sev === f ? "text-background/70" : "text-muted-foreground"),
								children: n(f)
							})]
						}, f))
					}),
					(0, import_jsx_runtime.jsx)(Input, {
						type: "search",
						value: q,
						onChange: (e) => setQ(e.target.value),
						placeholder: "Find an event, type or task…",
						"aria-label": "Find an event",
						className: "h-10"
					}),
					(0, import_jsx_runtime.jsxs)(Select, {
						value: source,
						onValueChange: setSource,
						children: [(0, import_jsx_runtime.jsx)(SelectTrigger, {
							className: "h-10 w-full",
							"aria-label": "Filter by source",
							children: (0, import_jsx_runtime.jsx)(SelectValue, {})
						}), (0, import_jsx_runtime.jsxs)(SelectContent, { children: [(0, import_jsx_runtime.jsx)(SelectItem, {
							value: "all",
							children: "All sources"
						}), sources.map((x) => (0, import_jsx_runtime.jsx)(SelectItem, {
							value: x,
							children: x
						}, x))] })]
					})
				]
			}),
			events.length > 0 && !shown.length ? (0, import_jsx_runtime.jsxs)("div", {
				className: "panel grid justify-items-start gap-2 px-4 py-5 text-sm",
				children: [(0, import_jsx_runtime.jsx)("span", {
					className: "font-medium",
					children: "No event matches these filters"
				}), (0, import_jsx_runtime.jsx)(Button, {
					size: "sm",
					variant: "outline",
					onClick: () => {
						setSev("all");
						setSource("all");
						setQ("");
					},
					children: "Clear filters"
				})]
			}) : (0, import_jsx_runtime.jsxs)("div", {
				className: "grid gap-2",
				children: [events.length > 0 && (0, import_jsx_runtime.jsxs)("div", {
					className: "flex flex-wrap items-center justify-between gap-2 px-0.5",
					children: [(0, import_jsx_runtime.jsx)("span", {
						className: "text-xs text-muted-foreground",
						children: mode === "grouped" ? `${groups.length} distinct ${groups.length === 1 ? "event" : "events"} in ${shown.length} recorded` : `${shown.length}${filtered ? ` of ${events.length}` : ""} recent events, newest first`
					}), (0, import_jsx_runtime.jsx)("div", {
						role: "group",
						"aria-label": "Activity view",
						className: "inline-flex rounded-md border bg-card p-0.5",
						children: ["grouped", "timeline"].map((v) => (0, import_jsx_runtime.jsx)("button", {
							type: "button",
							"aria-pressed": mode === v,
							onClick: () => setView(v),
							className: cn("h-7 rounded-[5px] px-2.5 text-xs font-medium transition-colors", mode === v ? "bg-foreground text-background" : "text-muted-foreground hover:text-foreground"),
							children: v === "grouped" ? "Grouped" : "Timeline"
						}, v))
					})]
				}), mode === "grouped" && events.length > 0 ? (0, import_jsx_runtime.jsx)(Panel, { children: groups.map((g) => (0, import_jsx_runtime.jsx)(PanelRow, {
					className: changes[`event:${g.latest.id}`] && "desk-flash",
					lead: (0, import_jsx_runtime.jsx)(Dot, { tone: SEV.high.includes(g.latest.severity) ? "danger" : SEV.medium.includes(g.latest.severity) ? "warning" : "neutral" }),
					title: (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
						g.latest.title,
						" ",
						(0, import_jsx_runtime.jsx)(ChangeMark, {
							c: changes[`event:${g.latest.id}`],
							className: "align-[1px]"
						})
					] }),
					onClick: g.latest.task ? () => open({
						kind: "task",
						key: g.latest.task
					}) : void 0,
					meta: (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
						g.latest.source,
						g.latest.task && (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [" · ", (0, import_jsx_runtime.jsx)("span", {
							className: "font-mono",
							children: g.latest.task
						})] }),
						" · ",
						g.count > 1 ? (0, import_jsx_runtime.jsxs)("span", {
							title: `${when(g.first)} – ${when(g.last)}`,
							children: [
								"last ",
								ago(g.last),
								" ago · first ",
								ago(g.first),
								" ago"
							]
						}) : (0, import_jsx_runtime.jsxs)("span", {
							title: when(g.last),
							children: [ago(g.last), " ago"]
						})
					] }),
					trail: g.count > 1 ? (0, import_jsx_runtime.jsxs)("span", {
						className: "num rounded-full bg-muted px-2 py-0.5 font-medium text-foreground",
						"aria-label": `recorded ${g.count} times`,
						children: ["×", g.count]
					}) : void 0
				}, g.key)) }) : (0, import_jsx_runtime.jsx)("div", {
					className: cn(events.length > 0 && "panel px-4 py-3"),
					children: (0, import_jsx_runtime.jsx)(EventList, {
						events: shown,
						grouped: true,
						onTask: (key) => open({
							kind: "task",
							key
						})
					})
				})]
			})
		] });
	}
	var IMPACT = {
		CRITICAL: "business-critical",
		HIGH: "high impact",
		MEDIUM: "medium impact",
		LOW: "low impact"
	};
	var ServiceRow = ({ name, sub, risk, status }) => (0, import_jsx_runtime.jsxs)("div", {
		className: "flex min-h-12 items-center gap-3 border-b border-border/70 py-2 text-sm last:border-0",
		children: [
			(0, import_jsx_runtime.jsxs)("div", {
				className: "min-w-0 flex-1 [overflow-wrap:anywhere]",
				children: [
					(0, import_jsx_runtime.jsx)("div", {
						className: "font-medium",
						children: name
					}),
					(0, import_jsx_runtime.jsx)("div", {
						className: "text-xs text-muted-foreground",
						children: sub
					}),
					risk && (0, import_jsx_runtime.jsx)("div", {
						className: "text-xs text-muted-foreground sm:hidden",
						children: IMPACT[risk] ?? risk.toLowerCase()
					})
				]
			}),
			risk && (0, import_jsx_runtime.jsx)("span", {
				className: "w-28 shrink-0 text-right text-xs whitespace-nowrap text-muted-foreground max-sm:hidden",
				title: "How critical this service is to the business",
				children: IMPACT[risk] ?? risk.toLowerCase()
			}),
			(0, import_jsx_runtime.jsx)("span", {
				className: "max-w-44 shrink-0 text-right",
				children: status
			})
		]
	});
	function InstallApp() {
		const [error, setError] = (0, import__desk_react.useState)(null);
		const [ready, setReady] = (0, import__desk_react.useState)(false);
		const standalone = installed();
		const ios = /iPhone|iPad|iPod/i.test(navigator.userAgent);
		(0, import__desk_react.useEffect)(() => {
			if (serviceWorker) serviceWorker.then(() => setReady(true)).catch(() => setError("Service worker registration failed. Reload while online, then try again."));
		}, []);
		return (0, import_jsx_runtime.jsx)(Section$1, {
			title: "Install on your phone",
			children: standalone ? (0, import_jsx_runtime.jsx)("p", {
				className: "text-sm",
				children: "SEZ Company is running as an installed app."
			}) : !serviceWorker ? (0, import_jsx_runtime.jsx)("p", {
				className: "text-sm text-muted-foreground",
				children: "Installation is unavailable here. Open this site over HTTPS in a browser that supports service workers."
			}) : (0, import_jsx_runtime.jsxs)("div", {
				className: "grid gap-2 text-sm",
				children: [
					(0, import_jsx_runtime.jsx)("p", { children: ios ? "In Safari, tap Share, then Add to Home Screen, then Add." : "Open your browser menu and choose Install app or Add to Home Screen." }),
					(0, import_jsx_runtime.jsx)("p", {
						className: "text-xs text-muted-foreground",
						children: "The installed app needs a connection and your Cloudflare Access sign-in to show company data."
					}),
					error ? (0, import_jsx_runtime.jsx)("p", {
						role: "alert",
						className: "text-destructive",
						children: error
					}) : (0, import_jsx_runtime.jsx)("p", {
						className: "text-xs text-muted-foreground",
						children: ready ? "App support ready" : "Checking app support…"
					})
				]
			})
		});
	}
	var sha7 = (v) => v && /^[0-9a-f]{7,40}$/.test(v) ? v.slice(0, 7) : null;
	function Releases() {
		const r = useData().runtime;
		const api = sha7(r?.api.git_sha), worker = sha7(r?.worker.git_sha);
		const schemaOk = !!r && !!r.migration.database && r.migration.database === r.migration.code_head;
		return (0, import_jsx_runtime.jsxs)(Panel, {
			title: "Releases",
			description: "What runs in production, from the API's own runtime facts",
			children: [(0, import_jsx_runtime.jsx)(PanelRow, {
				lead: (0, import_jsx_runtime.jsx)(Dot, { tone: !r ? "warning" : r.drift.length ? "danger" : api ? "success" : "warning" }),
				title: (0, import_jsx_runtime.jsxs)("span", {
					className: "flex min-w-0 flex-wrap items-baseline gap-x-3",
					children: [(0, import_jsx_runtime.jsx)("span", { children: "Running version" }), (0, import_jsx_runtime.jsx)("span", {
						className: "num font-mono text-[13px]",
						children: api ?? "unknown"
					})]
				}),
				meta: !r ? "Runtime facts are missing from this API" : [
					r.api.started_at && `API started ${ago(r.api.started_at)} ago`,
					worker ? worker === api ? "worker on the same commit" : `worker on ${worker}` : "worker commit unknown",
					schemaOk ? `schema ${r.migration.database} matches the code` : `schema ${r.migration.database ?? "unknown"} · code head ${r.migration.code_head ?? "unknown"}`,
					...r.drift
				].filter(Boolean).join(" · ")
			}), (0, import_jsx_runtime.jsx)(PanelRow, {
				lead: (0, import_jsx_runtime.jsx)(Dot, { tone: "neutral" }),
				title: "Release gateway",
				meta: "Not reported by this API: no candidate, review, signature, host verification or ledger state is visible to the Desk. A merged pull request or green CI is not a deployment; the running version above is the only deployment evidence shown."
			})]
		});
	}
	function HealthPage() {
		const d = useData();
		const r = d.health.resources;
		const collection = d.health.collection ?? {
			containers: "UNKNOWN",
			container_health: "UNKNOWN"
		};
		const seen = r.at ? new Date(r.at) : null;
		const stale = !!seen && Date.now() - seen.getTime() > 18e5;
		const { go } = useDesk();
		const b = d.health.backup;
		const restore = d.health.last_restore;
		const watchdogConditions = d.health.watchdog_conditions ?? [];
		const watchdog = watchdogView(d.health);
		const services = d.health.services;
		const checks = systemChecks(d, useNow("minute"));
		const { problems, verified } = byUrgency(checks);
		const row = (c) => (0, import_jsx_runtime.jsx)(PanelRow, {
			onClick: c.page ? () => go(c.page) : void 0,
			lead: (0, import_jsx_runtime.jsx)(Dot, { tone: c.tone }),
			title: (0, import_jsx_runtime.jsxs)("span", {
				className: "flex min-w-0 items-baseline gap-3",
				children: [(0, import_jsx_runtime.jsx)("span", {
					className: "shrink-0",
					children: c.label
				}), (0, import_jsx_runtime.jsx)("span", {
					className: cn("truncate text-[13px] font-medium", c.tone === "danger" ? "text-destructive" : c.tone === "warning" ? "text-warning" : c.tone === "success" ? "text-success" : "text-muted-foreground"),
					children: c.value
				})]
			}),
			meta: c.detail,
			trail: c.page ? (0, import_jsx_runtime.jsx)(ChevronRight, { className: "size-4 text-muted-foreground/50" }) : void 0
		}, c.key);
		return (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
			(0, import_jsx_runtime.jsx)(PageHeader, {
				title: "System status",
				description: "What needs attention first; every verified check, with its evidence, below."
			}),
			problems.length > 0 ? (0, import_jsx_runtime.jsx)(Panel, {
				title: "Needs attention",
				count: problems.length,
				description: "Failing, late or not proven by evidence",
				children: problems.map(row)
			}) : checks.length ? (0, import_jsx_runtime.jsx)(Calm, {
				title: "Every check is verified",
				children: "Each one is backed by recorded evidence."
			}) : (0, import_jsx_runtime.jsx)(Calm, {
				title: "No checks reported",
				children: "This API reported nothing to verify; that is not a healthy result."
			}),
			verified.length > 0 && (0, import_jsx_runtime.jsx)("div", {
				className: "-mt-2",
				children: (0, import_jsx_runtime.jsx)(Expandable, {
					summary: (0, import_jsx_runtime.jsxs)("span", {
						className: "text-[13px]",
						children: [(0, import_jsx_runtime.jsxs)("span", {
							className: "font-medium",
							children: [
								verified.length,
								" of ",
								checks.length,
								" checks verified"
							]
						}), (0, import_jsx_runtime.jsxs)(Muted, { children: [" · ", verified.map((c) => c.label).join(", ")] })]
					}),
					children: (0, import_jsx_runtime.jsx)(Panel, {
						title: "Verified",
						children: verified.map(row)
					})
				})
			}),
			(0, import_jsx_runtime.jsx)(Releases, {}),
			(0, import_jsx_runtime.jsxs)(Disclosure, {
				title: "Details",
				hint: "host, services, watchdog conditions, backup and restore, phone install",
				children: [
					(0, import_jsx_runtime.jsxs)(Section$1, {
						title: "Host",
						action: seen ? (0, import_jsx_runtime.jsx)("span", {
							className: cn("num", stale && "text-warning"),
							title: `Watchdog reading · ${when(r.at)}`,
							children: stale ? `Stale · read ${ago(r.at)} ago · watchdog may not be running` : `Read ${ago(r.at)} ago`
						}) : (0, import_jsx_runtime.jsx)("span", { children: "No metrics persisted" }),
						children: [
							(0, import_jsx_runtime.jsx)("div", {
								className: "grid gap-6 sm:grid-cols-3",
								children: [
									["CPU", r.cpu_percent],
									["Memory", r.ram_percent],
									["Disk", r.disk_percent]
								].map(([label, v]) => (0, import_jsx_runtime.jsxs)("div", {
									className: "grid gap-2",
									children: [
										(0, import_jsx_runtime.jsxs)("div", {
											className: "flex items-baseline justify-between text-sm",
											children: [(0, import_jsx_runtime.jsx)(Muted, { children: label }), (0, import_jsx_runtime.jsx)("b", {
												className: cn("num text-lg font-semibold", v == null && "text-muted-foreground", stale && "opacity-70"),
												children: v == null ? "—" : `${v}%`
											})]
										}),
										(0, import_jsx_runtime.jsx)("div", {
											className: "h-1 overflow-hidden rounded-full bg-muted",
											children: v != null && (0, import_jsx_runtime.jsx)("i", {
												className: cn("block h-full rounded-full", v >= 90 ? "bg-destructive" : v >= 75 ? "bg-warning" : "bg-success", stale && "opacity-50"),
												style: { width: `${Math.min(100, v)}%` }
											})
										}),
										v == null && (0, import_jsx_runtime.jsx)("span", {
											className: "text-xs text-muted-foreground",
											children: seen ? "Not collected" : "No metrics persisted"
										})
									]
								}, label))
							}),
							(0, import_jsx_runtime.jsx)("p", {
								className: "text-xs text-muted-foreground",
								children: "The latest watchdog reading only: host history is not recorded, so no trend is drawn."
							}),
							(0, import_jsx_runtime.jsx)(Facts, { items: [["Container snapshot", (0, import_jsx_runtime.jsx)(Status, {
								value: collection.containers,
								label: collection.containers === "OK" ? "Complete" : "Unknown",
								tone: collection.containers === "OK" ? "success" : "warning"
							}, "snapshot")], ["Container health", (0, import_jsx_runtime.jsx)(Status, {
								value: collection.container_health,
								label: collection.container_health === "OK" ? "Complete" : "Unknown",
								tone: collection.container_health === "OK" ? "success" : "warning"
							}, "health")]] })
						]
					}),
					(0, import_jsx_runtime.jsxs)("div", {
						className: "grid grid-cols-1 gap-10 lg:grid-cols-[1.4fr_1fr]",
						children: [
							(0, import_jsx_runtime.jsx)(Section$1, {
								title: "Services",
								children: services.map((s) => (0, import_jsx_runtime.jsx)(ServiceRow, {
									name: s.name,
									sub: `${s.key} · ${s.last_verified ? `verified ${ago(s.last_verified)} ago` : "not verified yet"}`,
									risk: s.risk,
									status: s.last_verified ? (0, import_jsx_runtime.jsx)(Status, { value: s.status }) : (0, import_jsx_runtime.jsx)(Status, {
										value: "UNKNOWN",
										label: "Registered, not verified"
									})
								}, s.key))
							}),
							(0, import_jsx_runtime.jsx)(Section$1, {
								title: "Active watchdog conditions",
								action: (0, import_jsx_runtime.jsx)("span", {
									className: cn("num text-xs", watchdog.reported ? "text-muted-foreground" : "text-warning"),
									children: watchdog.count
								}),
								children: watchdogConditions.length ? (0, import_jsx_runtime.jsx)("div", {
									className: "grid",
									children: watchdogConditions.map((condition) => (0, import_jsx_runtime.jsxs)("div", {
										className: "grid gap-1 border-b border-border/70 py-3 last:border-0",
										children: [
											(0, import_jsx_runtime.jsxs)("div", {
												className: "flex items-start justify-between gap-3",
												children: [(0, import_jsx_runtime.jsxs)("div", {
													className: "min-w-0",
													children: [(0, import_jsx_runtime.jsx)("div", {
														className: "text-sm font-medium [overflow-wrap:anywhere]",
														children: condition.title
													}), (0, import_jsx_runtime.jsxs)("div", {
														className: "text-xs text-muted-foreground",
														children: [
															condition.type,
															" · episode ",
															condition.episode,
															" · ",
															condition.delivery_status
														]
													})]
												}), (0, import_jsx_runtime.jsx)(Status, { value: condition.severity })]
											}),
											condition.detail && (0, import_jsx_runtime.jsx)("div", {
												className: "text-xs text-muted-foreground [overflow-wrap:anywhere]",
												children: condition.detail
											}),
											(0, import_jsx_runtime.jsxs)("div", {
												className: "text-xs text-muted-foreground",
												children: ["Last observed ", condition.observed_at ? `${ago(condition.observed_at)} ago` : "UNKNOWN"]
											})
										]
									}, `${condition.event_id}:${condition.episode}`))
								}) : (0, import_jsx_runtime.jsx)("p", {
									className: "text-sm text-muted-foreground",
									children: watchdog.empty
								})
							}),
							(0, import_jsx_runtime.jsxs)("div", {
								className: "grid content-start gap-10",
								children: [(0, import_jsx_runtime.jsx)(Section$1, {
									title: "Backup",
									action: b ? (0, import_jsx_runtime.jsx)(Status, {
										value: !b.ok ? "FAILED" : b.verified === true ? "VERIFIED" : b.integrity_verified && b.uploaded === false ? "LOCAL_ONLY" : "UNKNOWN",
										label: !b.ok ? "Failed" : b.verified === true ? "Off-site verified" : b.integrity_verified && b.uploaded === false ? "Local only" : b.uploaded === true ? "Off-site proof missing" : "Source or integrity unknown",
										tone: !b.ok ? "danger" : b.verified === true ? "success" : b.integrity_verified && b.uploaded === false ? "warning" : "neutral"
									}) : void 0,
									children: b ? (0, import_jsx_runtime.jsx)(Facts, { items: [
										["Target", b.target],
										["Last run", `${when(b.at)} · ${ago(b.at)} ago`],
										["Run succeeded", b.ok ? "Yes" : "No"],
										["Uploaded off-site", b.uploaded == null ? "Unknown" : b.uploaded ? "Yes" : "No"],
										["Integrity reported", b.integrity_verified ? "Yes" : "No"],
										["Verified event linked", b.verified === true ? "Yes" : "No"]
									] }) : (0, import_jsx_runtime.jsx)(Calm, {
										title: "No backup recorded",
										children: "Nothing proves a restorable copy exists."
									})
								}), (0, import_jsx_runtime.jsx)(Section$1, {
									title: "Restore test",
									action: restore ? (0, import_jsx_runtime.jsx)(Status, {
										value: !restore.ok ? "FAILED" : restore.integrity_verified ? "PASSED" : "UNKNOWN",
										label: !restore.ok ? "Failed" : restore.integrity_verified ? "Passed" : "Unverified",
										tone: !restore.ok ? "danger" : restore.integrity_verified ? "success" : "warning"
									}) : void 0,
									children: restore ? (0, import_jsx_runtime.jsx)(Facts, { items: [
										["Target", restore.target],
										["Last attempt", `${when(restore.at)} · ${ago(restore.at)} ago`],
										["Outcome", !restore.ok ? "Failed" : restore.integrity_verified ? "Passed" : "Unverified"],
										["Source", restore.uploaded === true ? "Off-site copy" : restore.uploaded === false ? "Local copy" : "Unknown"]
									] }) : (0, import_jsx_runtime.jsx)(Calm, {
										title: "No restore test recorded",
										children: "Backup integrity checks do not prove a restore succeeded."
									})
								})]
							})
						]
					}),
					(0, import_jsx_runtime.jsxs)("p", {
						className: "text-sm text-muted-foreground",
						children: [
							"Worker, providers and loops: ",
							(0, import_jsx_runtime.jsx)("button", {
								className: "inline-flex min-h-6 items-center underline-offset-2 hover:text-foreground hover:underline",
								onClick: () => go("automation"),
								children: "Automation"
							}),
							" · Costs: ",
							(0, import_jsx_runtime.jsx)("button", {
								className: "inline-flex min-h-6 items-center underline-offset-2 hover:text-foreground hover:underline",
								onClick: () => go("finance"),
								children: "Finance"
							})
						]
					}),
					(0, import_jsx_runtime.jsx)(InstallApp, {})
				]
			})
		] });
	}
	// \0desk:recharts.mjs
	var Bar = DeskCharts.Bar;
	var BarChart = DeskCharts.BarChart;
	var CartesianGrid = DeskCharts.CartesianGrid;
	var Legend = DeskCharts.Legend;
	var Line = DeskCharts.Line;
	var LineChart = DeskCharts.LineChart;
	DeskCharts.Pie;
	DeskCharts.PieChart;
	var ResponsiveContainer = DeskCharts.ResponsiveContainer;
	var Tooltip = DeskCharts.Tooltip;
	var XAxis = DeskCharts.XAxis;
	var YAxis = DeskCharts.YAxis;
	// src/components/ui/chart.tsx
	var THEMES$1 = {
		light: "",
		dark: ".dark"
	};
	var INITIAL_DIMENSION = {
		width: 320,
		height: 200
	};
	var ChartContext = import__desk_react.createContext(null);
	function useChart() {
		const context = import__desk_react.useContext(ChartContext);
		if (!context) throw new Error("useChart must be used within a <ChartContainer />");
		return context;
	}
	function ChartContainer({ id, className, children, config, initialDimension = INITIAL_DIMENSION, ...props }) {
		const uniqueId = import__desk_react.useId();
		const chartId = `chart-${id ?? uniqueId.replace(/:/g, "")}`;
		return (0, import_jsx_runtime.jsx)(ChartContext.Provider, {
			value: { config },
			children: (0, import_jsx_runtime.jsxs)("div", {
				"data-slot": "chart",
				"data-chart": chartId,
				className: cn("flex aspect-video justify-center text-xs [&_.recharts-cartesian-axis-tick_text]:fill-muted-foreground [&_.recharts-cartesian-axis-tick-value]:fill-muted-foreground [&_.recharts-cartesian-grid_line[stroke='#ccc']]:stroke-border/50 [&_.recharts-curve.recharts-tooltip-cursor]:stroke-border [&_.recharts-dot[stroke='#fff']]:stroke-transparent [&_.recharts-layer]:outline-hidden [&_.recharts-polar-grid_[stroke='#ccc']]:stroke-border [&_.recharts-radial-bar-background-sector]:fill-muted [&_.recharts-rectangle.recharts-tooltip-cursor]:fill-muted [&_.recharts-reference-line_[stroke='#ccc']]:stroke-border [&_.recharts-sector]:outline-hidden [&_.recharts-sector[stroke='#fff']]:stroke-transparent [&_.recharts-surface]:outline-hidden", className),
				...props,
				children: [(0, import_jsx_runtime.jsx)(ChartStyle, {
					id: chartId,
					config
				}), (0, import_jsx_runtime.jsx)(ResponsiveContainer, {
					initialDimension,
					children
				})]
			})
		});
	}
	var ChartStyle = ({ id, config }) => {
		const colorConfig = Object.entries(config).filter(([, config]) => config.theme ?? config.color);
		if (!colorConfig.length) return null;
		return (0, import_jsx_runtime.jsx)("style", { dangerouslySetInnerHTML: { __html: Object.entries(THEMES$1).map(([theme, prefix]) => `
${prefix} [data-chart=${id}] {
${colorConfig.map(([key, itemConfig]) => {
			const color = itemConfig.theme?.[theme] ?? itemConfig.color;
			return color ? `  --color-${key}: ${color};` : null;
		}).join("\n")}
}
`).join("\n") } });
	};
	var ChartTooltip = Tooltip;
	function ChartTooltipContent({ active, payload, className, indicator = "dot", hideLabel = false, hideIndicator = false, label, labelFormatter, labelClassName, formatter, color, nameKey, labelKey }) {
		const { config } = useChart();
		const tooltipLabel = import__desk_react.useMemo(() => {
			if (hideLabel || !payload?.length) return null;
			const [item] = payload;
			const key = `${labelKey ?? item?.dataKey ?? item?.name ?? "value"}`;
			const itemConfig = getPayloadConfigFromPayload(config, item, key);
			const value = !labelKey && typeof label === "string" ? config[label]?.label ?? label : itemConfig?.label;
			if (labelFormatter) return (0, import_jsx_runtime.jsx)("div", {
				className: cn("font-medium", labelClassName),
				children: labelFormatter(value, payload)
			});
			if (!value) return null;
			return (0, import_jsx_runtime.jsx)("div", {
				className: cn("font-medium", labelClassName),
				children: value
			});
		}, [
			label,
			labelFormatter,
			payload,
			hideLabel,
			labelClassName,
			config,
			labelKey
		]);
		if (!active || !payload?.length) return null;
		const nestLabel = payload.length === 1 && indicator !== "dot";
		return (0, import_jsx_runtime.jsxs)("div", {
			className: cn("grid min-w-32 items-start gap-1.5 rounded-lg border border-border/50 bg-background px-2.5 py-1.5 text-xs shadow-xl", className),
			children: [!nestLabel ? tooltipLabel : null, (0, import_jsx_runtime.jsx)("div", {
				className: "grid gap-1.5",
				children: payload.filter((item) => item.type !== "none").map((item, index) => {
					const key = `${nameKey ?? item.name ?? item.dataKey ?? "value"}`;
					const itemConfig = getPayloadConfigFromPayload(config, item, key);
					const indicatorColor = color ?? item.payload?.fill ?? item.color;
					return (0, import_jsx_runtime.jsx)("div", {
						className: cn("flex w-full flex-wrap items-stretch gap-2 [&>svg]:h-2.5 [&>svg]:w-2.5 [&>svg]:text-muted-foreground", indicator === "dot" && "items-center"),
						children: formatter && item?.value !== void 0 && item.name ? formatter(item.value, item.name, item, index, item.payload) : (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [itemConfig?.icon ? (0, import_jsx_runtime.jsx)(itemConfig.icon, {}) : !hideIndicator && (0, import_jsx_runtime.jsx)("div", {
							className: cn("shrink-0 rounded-[2px] border-(--color-border) bg-(--color-bg)", {
								"h-2.5 w-2.5": indicator === "dot",
								"w-1": indicator === "line",
								"w-0 border-[1.5px] border-dashed bg-transparent": indicator === "dashed",
								"my-0.5": nestLabel && indicator === "dashed"
							}),
							style: {
								"--color-bg": indicatorColor,
								"--color-border": indicatorColor
							}
						}), (0, import_jsx_runtime.jsxs)("div", {
							className: cn("flex flex-1 justify-between gap-4 leading-none", nestLabel ? "items-end" : "items-center"),
							children: [(0, import_jsx_runtime.jsxs)("div", {
								className: "grid gap-1.5",
								children: [nestLabel ? tooltipLabel : null, (0, import_jsx_runtime.jsx)("span", {
									className: "text-muted-foreground",
									children: itemConfig?.label ?? item.name
								})]
							}), item.value != null && (0, import_jsx_runtime.jsx)("span", {
								className: "font-mono font-medium text-foreground tabular-nums",
								children: typeof item.value === "number" ? item.value.toLocaleString() : String(item.value)
							})]
						})] })
					}, index);
				})
			})]
		});
	}
	var ChartLegend = Legend;
	function ChartLegendContent({ className, hideIcon = false, payload, verticalAlign = "bottom", nameKey }) {
		const { config } = useChart();
		if (!payload?.length) return null;
		return (0, import_jsx_runtime.jsx)("div", {
			className: cn("flex items-center justify-center gap-4", verticalAlign === "top" ? "pb-3" : "pt-3", className),
			children: payload.filter((item) => item.type !== "none").map((item, index) => {
				const key = `${nameKey ?? item.dataKey ?? "value"}`;
				const itemConfig = getPayloadConfigFromPayload(config, item, key);
				return (0, import_jsx_runtime.jsxs)("div", {
					className: cn("flex items-center gap-1.5 [&>svg]:h-3 [&>svg]:w-3 [&>svg]:text-muted-foreground"),
					children: [itemConfig?.icon && !hideIcon ? (0, import_jsx_runtime.jsx)(itemConfig.icon, {}) : (0, import_jsx_runtime.jsx)("div", {
						className: "h-2 w-2 shrink-0 rounded-[2px]",
						style: { backgroundColor: item.color }
					}), itemConfig?.label]
				}, index);
			})
		});
	}
	function getPayloadConfigFromPayload(config, payload, key) {
		if (typeof payload !== "object" || payload === null) return;
		const payloadPayload = "payload" in payload && typeof payload.payload === "object" && payload.payload !== null ? payload.payload : void 0;
		let configLabelKey = key;
		if (key in payload && typeof payload[key] === "string") configLabelKey = payload[key];
		else if (payloadPayload && key in payloadPayload && typeof payloadPayload[key] === "string") configLabelKey = payloadPayload[key];
		return configLabelKey in config ? config[configLabelKey] : config[key];
	}
	// src/lib/trend-access.ts
	var refused = false;
	var trendRefused = () => refused;
	function trendFailure(e) {
		if (e instanceof ApiError && e.status === 403) {
			refused = true;
			return "forbidden";
		}
		return "failed";
	}
	var TREND_MESSAGE = {
		forbidden: "History is not available to the Desk: the API does not allow this read. The latest value still stands.",
		failed: "The trend could not be loaded. The latest value still stands."
	};
	// src/components/trend.tsx
	function MetricTrend({ m, onRefused }) {
		const [load, setLoad] = (0, import__desk_react.useState)(() => trendRefused() ? {
			status: "error",
			why: "forbidden"
		} : { status: "loading" });
		(0, import__desk_react.useEffect)(() => {
			if (trendRefused()) return;
			let live = true;
			setLoad({ status: "loading" });
			metricSeries(m).then((series) => {
				if (live) setLoad({
					status: "ok",
					series
				});
			}, (e) => {
				if (!live) return;
				const why = trendFailure(e);
				setLoad({
					status: "error",
					why
				});
				if (why === "forbidden") onRefused?.();
			});
			return () => {
				live = false;
			};
		}, [
			m.source,
			m.subject,
			m.metric,
			m.window
		]);
		return (0, import_jsx_runtime.jsxs)("figure", {
			className: "surface-panel grid min-w-0 gap-2 p-3.5",
			children: [
				(0, import_jsx_runtime.jsxs)("figcaption", {
					className: "flex min-w-0 items-baseline justify-between gap-2",
					children: [(0, import_jsx_runtime.jsx)("span", {
						className: "min-w-0 truncate text-sm font-medium",
						title: m.label ?? m.metric,
						children: metricName(m)
					}), m.window && (0, import_jsx_runtime.jsx)("span", {
						className: "num shrink-0 text-xs text-muted-foreground",
						children: m.window
					})]
				}),
				load.status === "loading" && (0, import_jsx_runtime.jsx)(Muted, {
					className: "text-xs",
					children: "Loading the last 30 days…"
				}),
				load.status === "error" && (0, import_jsx_runtime.jsx)(Muted, {
					className: "text-xs",
					children: TREND_MESSAGE[load.why]
				}),
				load.status === "ok" && (0, import_jsx_runtime.jsx)(TrendBody, { series: load.series })
			]
		});
	}
	function TrendBody({ series }) {
		if (series.points.length === 0) return (0, import_jsx_runtime.jsx)(Muted, {
			className: "text-xs",
			children: "No readings in the last 30 days. Nothing is drawn."
		});
		if (series.points.length === 1) return (0, import_jsx_runtime.jsxs)(Muted, {
			className: "text-xs",
			children: [
				"One reading so far, ",
				when(series.points[0].observed_at),
				". A trend needs two."
			]
		});
		const rows = series.points.map((p) => ({
			t: new Date(p.observed_at).getTime(),
			value: p.value
		}));
		const config = { value: {
			label: series.metric.replaceAll("_", " ") + (series.unit ? ` · ${series.unit}` : ""),
			color: "var(--chart-1)"
		} };
		return (0, import_jsx_runtime.jsx)(ChartContainer, {
			config,
			className: "aspect-auto h-36 w-full",
			children: (0, import_jsx_runtime.jsxs)(LineChart, {
				data: rows,
				margin: {
					left: 0,
					right: 8,
					top: 8,
					bottom: 0
				},
				children: [
					(0, import_jsx_runtime.jsx)(CartesianGrid, { vertical: false }),
					(0, import_jsx_runtime.jsx)(XAxis, {
						dataKey: "t",
						type: "number",
						scale: "time",
						domain: ["dataMin", "dataMax"],
						tickLine: false,
						axisLine: false,
						minTickGap: 28,
						tickFormatter: (t) => new Date(t).toLocaleDateString([], {
							month: "short",
							day: "numeric"
						})
					}),
					(0, import_jsx_runtime.jsx)(YAxis, {
						domain: ["auto", "auto"],
						tickLine: false,
						axisLine: false,
						width: 44,
						tickFormatter: (v) => fmtNum(Number(v))
					}),
					(0, import_jsx_runtime.jsx)(ChartTooltip, { content: (0, import_jsx_runtime.jsx)(ChartTooltipContent, { labelFormatter: (_, payload) => {
						const t = (payload?.[0])?.payload?.t;
						return typeof t === "number" ? new Date(t).toLocaleString([], {
							month: "short",
							day: "numeric",
							hour: "2-digit",
							minute: "2-digit"
						}) : null;
					} }) }),
					(0, import_jsx_runtime.jsx)(Line, {
						dataKey: "value",
						type: "linear",
						stroke: "var(--color-value)",
						strokeWidth: 2,
						dot: rows.length < 12,
						isAnimationActive: false
					})
				]
			})
		});
	}
	function TrendGrid({ metrics }) {
		const [refused, setRefused] = (0, import__desk_react.useState)(trendRefused);
		if (!metrics.length) return null;
		if (refused) return (0, import_jsx_runtime.jsxs)("p", {
			className: "flex items-start gap-2 rounded-lg border border-dashed px-3.5 py-2.5 text-xs text-muted-foreground",
			children: [(0, import_jsx_runtime.jsx)("span", {
				"aria-hidden": true,
				className: "mt-1 size-1.5 shrink-0 rounded-full bg-muted-foreground/50"
			}), "Trend history is not available to the Desk: the API does not allow this read. The latest reported values still stand."]
		});
		return (0, import_jsx_runtime.jsx)("div", {
			className: cn("grid gap-3", metrics.length > 1 && "sm:grid-cols-2"),
			children: metrics.map((m) => (0, import_jsx_runtime.jsx)(MetricTrend, {
				m,
				onRefused: () => setRefused(true)
			}, `${m.source}|${m.subject}|${m.metric}|${m.window}`))
		});
	}
	// src/pages/projects.tsx
	function useUnitFacts() {
		const d = useData();
		return (key) => ({
			work: d.tasks.filter((t) => t.business_unit === key && isOpen$1(t)),
			blocked: d.tasks.filter((t) => t.business_unit === key && ["BLOCKED", "FAILED"].includes(t.status)),
			incidents: d.incidents.filter((i) => i.business_unit === key)
		});
	}
	function MetricRows({ u, limit }) {
		const subs = subjects(u.metrics).slice(0, limit);
		if (!subs.length) return (0, import_jsx_runtime.jsx)(Calm, {
			title: "No metrics reported",
			children: "No value is shown until a source reports with provenance."
		});
		return (0, import_jsx_runtime.jsx)("div", {
			className: "grid divide-y divide-border/70",
			children: subs.map((x) => (0, import_jsx_runtime.jsxs)("div", {
				className: "grid grid-cols-[1fr_auto] items-baseline gap-x-6 gap-y-0.5 py-2.5 first:pt-0 last:pb-0",
				children: [
					(0, import_jsx_runtime.jsx)("span", {
						className: "min-w-0 truncate text-sm",
						children: x.label
					}),
					(0, import_jsx_runtime.jsxs)(Tooltip$1, { children: [(0, import_jsx_runtime.jsx)(TooltipTrigger, {
						asChild: true,
						children: (0, import_jsx_runtime.jsxs)("span", {
							className: "num text-right text-sm",
							children: [
								(0, import_jsx_runtime.jsx)("b", {
									className: "font-semibold",
									children: fmtNum(x.head.value)
								}),
								" ",
								(0, import_jsx_runtime.jsxs)(Muted, {
									className: "text-xs",
									children: [metricName(x.head), x.win && ` · ${x.win}`]
								})
							]
						})
					}), (0, import_jsx_runtime.jsxs)(TooltipContent, { children: [
						x.head.source,
						" · ",
						when(x.head.observed_at),
						staleSuffix(x.head)
					] })] }),
					(0, import_jsx_runtime.jsxs)("span", {
						className: cn("col-span-2 truncate text-xs text-muted-foreground", isUnverified(x.head) && "text-warning"),
						children: [
							x.head.source,
							" · ",
							ago(x.head.observed_at),
							" ago",
							staleSuffix(x.head),
							x.rest.length > 0 && ` · ${x.rest.map((r) => `${fmtNum(r.value)} ${metricName(r)}${staleSuffix(r)}`).join(" · ")}`
						]
					})
				]
			}, x.label + x.win + x.latest))
		});
	}
	function keyNumbers(u) {
		const mrr = reading(u, "mrr");
		if (mrr) {
			const subs = reading(u, "active_subscriptions"), total = reading(u, "revenue", "all_time");
			return [
				{
					text: `MRR ${usd(mrr.value)}`,
					stale: isUnverified(mrr),
					label: freshLabel(mrr)
				},
				...subs ? [{
					text: `${fmtNum(subs.value)} subscriptions`,
					stale: isUnverified(subs),
					label: freshLabel(subs)
				}] : [],
				...total ? [{
					text: `${usd(total.value)} all time`,
					stale: isUnverified(total),
					label: freshLabel(total)
				}] : []
			];
		}
		const h = subjects(u.metrics)[0];
		return h ? [{
			text: `${fmtNum(h.head.value)} ${metricName(h.head)}${h.win ? ` · ${h.win}` : ""}`,
			stale: isUnverified(h.head),
			label: freshLabel(h.head)
		}] : [];
	}
	function BusinessTable({ only } = {}) {
		const d = useData();
		const { go } = useDesk();
		const facts = useUnitFacts();
		const units = only ?? d.portfolio;
		if (!Array.isArray(units)) return (0, import_jsx_runtime.jsx)(Calm, {
			status: (0, import_jsx_runtime.jsx)(Status, { value: "UNKNOWN" }),
			title: "Portfolio unavailable",
			children: "This API version does not report it."
		});
		if (!units.length) return (0, import_jsx_runtime.jsx)(Calm, {
			title: "No business units recorded",
			children: "Units appear once the company records them. Nothing is estimated while none are recorded."
		});
		return (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [(0, import_jsx_runtime.jsx)("div", {
			className: "hidden lg:block",
			children: (0, import_jsx_runtime.jsx)(DataRows, {
				label: "Business units",
				rows: units,
				rowKey: (u) => u.key,
				titleHead: "Unit",
				title: (u) => (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [u.name, u.status !== "ACTIVE" && (0, import_jsx_runtime.jsx)(Muted, {
					className: "ml-2 text-xs font-normal",
					children: humanize(u.status)
				})] }),
				onRowClick: (u) => go("project", u.key),
				cols: [
					{
						head: "Key numbers",
						className: "num text-sm whitespace-normal",
						cell: (u) => {
							const nums = keyNumbers(u);
							return nums.length ? nums.map((n, i) => (0, import_jsx_runtime.jsxs)("span", {
								className: cn("block sm:inline sm:whitespace-nowrap", n.stale && "text-warning"),
								children: [
									i > 0 && (0, import_jsx_runtime.jsx)(Muted, {
										className: "max-sm:hidden",
										children: " · "
									}),
									n.text,
									n.stale && ` · ${n.label}`
								]
							}, n.text)) : (0, import_jsx_runtime.jsx)(Muted, { children: "Nothing reported" });
						}
					},
					{
						head: "Open work",
						className: "num text-right",
						cell: (u) => {
							const f = facts(u.key), open = f.work.length, attention = f.incidents.length + f.blocked.length;
							return (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [open || (0, import_jsx_runtime.jsx)(Muted, { children: "0" }), attention > 0 && (0, import_jsx_runtime.jsxs)("span", {
								className: "block text-xs text-warning",
								children: [attention, " attention"]
							})] });
						}
					},
					{
						head: "Data",
						className: "text-right text-xs text-muted-foreground",
						cell: (u) => (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [u.latest_at ? `${ago(u.latest_at)} ago` : "—", dataState(u).stale > 0 && (0, import_jsx_runtime.jsx)("span", {
							className: "block text-warning",
							children: dataSummary(u)
						})] })
					}
				]
			})
		}), (0, import_jsx_runtime.jsx)("ul", {
			className: "grid grid-cols-1 gap-3 sm:grid-cols-2 lg:hidden",
			"aria-label": "Business units",
			children: units.map((u) => {
				const f = facts(u.key), nums = keyNumbers(u), attention = f.incidents.length + f.blocked.length;
				const stale = dataState(u).stale > 0;
				return (0, import_jsx_runtime.jsx)("li", { children: (0, import_jsx_runtime.jsxs)("button", {
					type: "button",
					onClick: () => go("project", u.key),
					className: "group grid min-h-[178px] w-full content-start gap-4 rounded-xl border bg-card p-4 text-left transition-[border-color,background-color,box-shadow] duration-150 hover:border-brand/30 hover:bg-surface/70 hover:shadow-xs focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none",
					children: [
						(0, import_jsx_runtime.jsxs)("span", {
							className: "flex min-w-0 items-start justify-between gap-3",
							children: [(0, import_jsx_runtime.jsxs)("span", {
								className: "grid min-w-0 gap-1",
								children: [(0, import_jsx_runtime.jsx)("span", {
									className: "truncate text-[15px] font-semibold tracking-tight",
									children: u.name
								}), (0, import_jsx_runtime.jsxs)("span", {
									className: "text-xs text-muted-foreground",
									children: [
										u.priority,
										" priority · ",
										humanize(u.status)
									]
								})]
							}), (0, import_jsx_runtime.jsx)(Status, { value: u.status })]
						}),
						(0, import_jsx_runtime.jsxs)("span", {
							className: "grid gap-2 border-y border-border/70 py-3",
							children: [(0, import_jsx_runtime.jsx)("span", {
								className: "text-[11px] font-medium text-muted-foreground",
								children: "Key numbers"
							}), nums.length ? (0, import_jsx_runtime.jsx)("span", {
								className: "grid gap-1.5",
								children: nums.map((n) => (0, import_jsx_runtime.jsxs)("span", {
									className: "grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-2",
									children: [(0, import_jsx_runtime.jsx)("span", {
										className: cn("num min-w-0 [overflow-wrap:anywhere] text-[13px] font-semibold tracking-tight", n.stale && "text-warning"),
										children: n.text
									}), n.stale && (0, import_jsx_runtime.jsx)("span", {
										className: "text-right text-[11px] text-warning",
										children: n.label
									})]
								}, n.text))
							}) : (0, import_jsx_runtime.jsx)("span", {
								className: "text-[13px] text-muted-foreground",
								children: "No verified metrics reported"
							})]
						}),
						(0, import_jsx_runtime.jsxs)("span", {
							className: "flex items-center justify-between gap-3 text-xs",
							children: [(0, import_jsx_runtime.jsxs)("span", {
								className: "num text-muted-foreground",
								children: [
									f.work.length,
									" open work",
									attention > 0 && (0, import_jsx_runtime.jsxs)("span", {
										className: "text-warning",
										children: [
											" · ",
											attention,
											" needs attention"
										]
									})
								]
							}), (0, import_jsx_runtime.jsxs)("span", {
								className: "grid min-w-0 justify-items-end gap-1 text-right",
								children: [(0, import_jsx_runtime.jsx)("span", {
									className: "num text-muted-foreground",
									children: u.latest_at ? `${ago(u.latest_at)} ago` : "No observation"
								}), stale && (0, import_jsx_runtime.jsx)("span", {
									className: "max-w-full text-[11px] text-warning",
									children: dataSummary(u)
								})]
							})]
						})
					]
				}) }, u.key);
			})
		})] });
	}
	var LIVE = ["ACTIVE", "EXPERIMENT"];
	function ProjectsPage() {
		const d = useData();
		const { open } = useDesk();
		const facts = useUnitFacts();
		const units = d.portfolio ?? [];
		const live = units.filter((u) => LIVE.includes(u.status)), rest = units.filter((u) => !LIVE.includes(u.status));
		const attention = units.filter((u) => {
			const f = facts(u.key);
			return f.incidents.length + f.blocked.length > 0;
		}).length;
		const c = d.current_priority;
		return (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
			(0, import_jsx_runtime.jsx)(PageHeader, {
				title: pageTitle("projects"),
				description: "Each business, its verified numbers and its work."
			}),
			(0, import_jsx_runtime.jsx)(FigureStrip, {
				label: "Portfolio at a glance",
				items: [
					{
						label: "Live",
						value: String(live.length),
						sub: "active business units"
					},
					{
						label: "Need attention",
						value: String(attention),
						tone: attention ? "warning" : void 0,
						sub: attention ? "stale or missing data" : "data is current"
					},
					{
						label: "Not active",
						value: String(rest.length),
						sub: "ideas and paused units"
					}
				]
			}),
			c && (0, import_jsx_runtime.jsxs)("section", {
				className: "panel grid gap-1.5 px-4 py-3.5",
				"aria-label": "Current priority",
				children: [
					(0, import_jsx_runtime.jsxs)("span", {
						className: "eyebrow",
						children: ["Current priority · ", c.kind === "goal" ? "goal" : "highest-priority open work"]
					}),
					(0, import_jsx_runtime.jsx)("button", {
						type: "button",
						className: "text-left text-[15px] font-semibold tracking-tight hover:underline disabled:no-underline",
						disabled: c.kind !== "task",
						onClick: () => c.kind === "task" && c.key && open({
							kind: "task",
							key: c.key
						}),
						children: c.title
					}),
					c.why && (0, import_jsx_runtime.jsx)("p", {
						className: "text-[13px] text-muted-foreground",
						children: c.why
					}),
					c.kind === "goal" && (c.metric || c.target || c.open_tasks === 0 || c.measure && !c.measure.latest) && (0, import_jsx_runtime.jsxs)("p", {
						className: "text-xs text-muted-foreground",
						children: [
							c.metric && c.target && (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
								c.metric,
								": ",
								c.baseline || "—",
								" → ",
								c.target
							] }),
							c.measure && !c.measure.latest && (0, import_jsx_runtime.jsx)("span", {
								className: "text-warning",
								children: " · no verified observation yet"
							}),
							c.open_tasks === 0 && (0, import_jsx_runtime.jsx)("span", {
								className: "text-warning",
								children: " · no open work serves it"
							})
						]
					})
				]
			}),
			!Array.isArray(d.portfolio) ? (0, import_jsx_runtime.jsx)(Calm, {
				status: (0, import_jsx_runtime.jsx)(Status, { value: "UNKNOWN" }),
				title: "Project data unavailable",
				children: "This API version does not report it."
			}) : !units.length ? (0, import_jsx_runtime.jsx)(Calm, {
				title: "No business units recorded",
				children: "Units appear once the company records them. Nothing is estimated while none are recorded."
			}) : (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [(0, import_jsx_runtime.jsxs)("section", {
				className: "grid gap-3",
				"aria-label": "Live businesses",
				children: [(0, import_jsx_runtime.jsxs)("h2", {
					className: "px-0.5 text-[15px] font-semibold tracking-tight",
					children: ["Live ", (0, import_jsx_runtime.jsx)("span", {
						className: "num text-[13px] font-normal text-muted-foreground",
						children: live.length
					})]
				}), live.length ? (0, import_jsx_runtime.jsx)(BusinessTable, { only: live }) : (0, import_jsx_runtime.jsx)("p", {
					className: "panel px-4 py-4 text-[13px] text-muted-foreground",
					children: "No business unit is active. Agents only take recurring work for active units."
				})]
			}), rest.length > 0 && (0, import_jsx_runtime.jsxs)(Collapsible, {
				className: "grid gap-3",
				children: [(0, import_jsx_runtime.jsxs)(CollapsibleTrigger, {
					className: "group flex min-h-11 items-center gap-2 px-0.5 text-left text-[15px] font-semibold tracking-tight",
					children: [
						(0, import_jsx_runtime.jsx)(ChevronRight, { className: "size-4 text-muted-foreground transition-transform group-data-[state=open]:rotate-90" }),
						"Not active",
						(0, import_jsx_runtime.jsxs)("span", {
							className: "num text-[13px] font-normal text-muted-foreground",
							children: [
								rest.length,
								" · ",
								[...new Set(rest.map((u) => humanize(u.status).toLowerCase()))].join(", ")
							]
						})
					]
				}), (0, import_jsx_runtime.jsx)(CollapsibleContent, { children: (0, import_jsx_runtime.jsx)(BusinessTable, { only: rest }) })]
			})] })
		] });
	}
	function UnitStats({ u }) {
		const cell = (label, r, f) => [
			label,
			r ? f(r.value) : "—",
			r ? `${ago(r.observed_at)} ago${staleSuffix(r)} · ${r.source}` : "not reported",
			isUnverified(r)
		];
		const stats = reading(u, "mrr") || reading(u, "revenue", "all_time") ? [
			cell("Revenue · all time", reading(u, "revenue", "all_time"), usd),
			cell("MRR", reading(u, "mrr"), usd),
			cell("Active subscriptions", reading(u, "active_subscriptions"), fmtNum),
			cell("This month", reading(u, "revenue", "mtd"), usd)
		] : subjects(u.metrics).slice(0, 4).map((x) => [
			`${humanize(x.head.metric)}${x.win ? ` · ${x.win}` : ""}`,
			fmtNum(x.head.value),
			`${ago(x.head.observed_at)} ago${staleSuffix(x.head)} · ${x.head.source} · ${x.label}`,
			isUnverified(x.head)
		]);
		if (!stats.length) return null;
		const cols = [
			"",
			"grid-cols-1",
			"grid-cols-2",
			"grid-cols-1 sm:grid-cols-3",
			"grid-cols-2 sm:grid-cols-4"
		][stats.length];
		return (0, import_jsx_runtime.jsx)("div", {
			className: cn("grid gap-px overflow-hidden rounded-lg border bg-border", cols),
			children: stats.map(([label, value, sub, stale]) => (0, import_jsx_runtime.jsx)(Stat, {
				label,
				value,
				sub,
				warn: stale
			}, label))
		});
	}
	function UnitGoals({ u }) {
		const d = useData();
		if (!d.catalog) return null;
		const projects = d.catalog.projects.filter((p) => p.business_unit === u.key);
		const keys = new Set(projects.map((p) => p.key));
		const goals = d.catalog.goals.filter((g) => g.project && keys.has(g.project));
		return (0, import_jsx_runtime.jsxs)("div", {
			className: "grid gap-10 lg:grid-cols-2",
			children: [(0, import_jsx_runtime.jsx)(Section$1, {
				title: "Goals",
				action: (0, import_jsx_runtime.jsx)("span", {
					className: "num",
					children: goals.length
				}),
				children: goals.length ? (0, import_jsx_runtime.jsx)("ul", {
					className: "grid grid-cols-1 divide-y divide-border/70",
					"aria-label": "Goals",
					children: goals.map((g) => (0, import_jsx_runtime.jsxs)("li", {
						className: "flex items-start justify-between gap-3 py-2 text-sm first:pt-0",
						children: [(0, import_jsx_runtime.jsx)("span", {
							className: "min-w-0 break-words",
							children: g.title
						}), (0, import_jsx_runtime.jsx)(Status, { value: g.status })]
					}, g.id))
				}) : (0, import_jsx_runtime.jsx)(Calm, {
					title: "No open goal",
					children: "Set a goal so work for this unit is measured against an outcome."
				})
			}), (0, import_jsx_runtime.jsx)(Section$1, {
				title: "Projects",
				action: (0, import_jsx_runtime.jsx)("span", {
					className: "num",
					children: projects.length
				}),
				children: projects.length ? (0, import_jsx_runtime.jsx)("ul", {
					className: "grid grid-cols-1 divide-y divide-border/70",
					"aria-label": "Projects",
					children: projects.map((p) => (0, import_jsx_runtime.jsxs)("li", {
						className: "flex items-start justify-between gap-3 py-2 text-sm first:pt-0",
						children: [(0, import_jsx_runtime.jsx)("span", {
							className: "min-w-0 break-words",
							children: p.name
						}), (0, import_jsx_runtime.jsx)("span", {
							className: "max-w-[45%] shrink-0 font-mono text-xs break-all text-muted-foreground",
							children: p.key
						})]
					}, p.key))
				}) : (0, import_jsx_runtime.jsx)(Calm, { title: "No projects recorded" })
			})]
		});
	}
	function ProjectDetail({ unitKey }) {
		const d = useData();
		const { open } = useDesk();
		const facts = useUnitFacts();
		const u = d.portfolio?.find((x) => x.key === unitKey);
		if (!u) return (0, import_jsx_runtime.jsx)(Calm, {
			title: `Project “${unitKey}” not found`,
			children: "It may have been renamed; open Projects to choose again."
		});
		const f = facts(u.key);
		const events = d.activity.filter((e) => e.business_unit === u.key).slice(0, 10);
		const agents = [...new Set(f.work.map((t) => t.agent).filter(Boolean))];
		const priority = d.tasks.filter((t) => t.business_unit === u.key && isOpen$1(t) && ["P0", "P1"].includes(t.priority))[0];
		return (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
			(0, import_jsx_runtime.jsx)(PageHeader, {
				eyebrow: "Business unit",
				title: u.name,
				description: `Priority ${u.priority} · ${dataSummary(u).toLowerCase()}`,
				meta: (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [(0, import_jsx_runtime.jsx)(Status, { value: u.status }), (0, import_jsx_runtime.jsx)(Summary, { parts: [[f.work.length, "open"], [
					f.incidents.length,
					f.incidents.length > 1 ? "incidents" : "incident",
					"warning"
				]] })] })
			}),
			(0, import_jsx_runtime.jsx)(Section$1, {
				title: "Business results",
				description: "Verified readings from reporting sources only. Task completion is not counted here.",
				children: u.metrics.length ? (0, import_jsx_runtime.jsxs)("div", {
					className: "grid gap-4",
					children: [(0, import_jsx_runtime.jsx)(UnitStats, { u }), (0, import_jsx_runtime.jsx)(TrendGrid, { metrics: u.metrics.filter((m) => !m.subject.startsWith("youtube:")).slice(0, 4) })]
				}) : (0, import_jsx_runtime.jsx)(Calm, {
					title: "No verified result reported",
					children: "Nothing is shown until a source reports for this project; that is unknown, not zero."
				})
			}),
			priority && (0, import_jsx_runtime.jsx)(Section$1, {
				title: "Current priority",
				children: (0, import_jsx_runtime.jsxs)(ListRow, {
					onClick: () => open({
						kind: "task",
						key: priority.key
					}),
					children: [(0, import_jsx_runtime.jsxs)("div", {
						className: "grid min-w-0 flex-1 gap-0.5",
						children: [(0, import_jsx_runtime.jsx)("span", {
							className: "truncate font-medium",
							children: priority.title
						}), (0, import_jsx_runtime.jsxs)("span", {
							className: "text-xs text-muted-foreground",
							children: [
								(0, import_jsx_runtime.jsx)(TaskKey, { k: priority.key }),
								" · ",
								priority.priority,
								" · ",
								priority.agent ?? "unassigned"
							]
						})]
					}), (0, import_jsx_runtime.jsx)(Status, { value: priority.status })]
				})
			}),
			(0, import_jsx_runtime.jsx)(UnitGoals, { u }),
			u.metrics.length > 0 && (0, import_jsx_runtime.jsx)(Section$1, {
				title: "All readings",
				children: (0, import_jsx_runtime.jsx)(MetricRows, {
					u,
					limit: 20
				})
			}),
			(0, import_jsx_runtime.jsxs)("div", {
				className: "grid gap-10 lg:grid-cols-2",
				children: [(0, import_jsx_runtime.jsx)(Section$1, {
					title: "Execution",
					description: agents.length ? `Agents on this work: ${agents.join(", ")}` : "No agent is assigned to open work here",
					action: (0, import_jsx_runtime.jsxs)("span", {
						className: "num",
						children: [f.work.length, " open"]
					}),
					children: f.work.length ? f.work.map((t) => (0, import_jsx_runtime.jsxs)(ListRow, {
						onClick: () => open({
							kind: "task",
							key: t.key
						}),
						children: [
							(0, import_jsx_runtime.jsx)(TaskKey, {
								k: t.key,
								className: "w-[72px] shrink-0"
							}),
							(0, import_jsx_runtime.jsx)("span", {
								className: "min-w-0 flex-1 truncate",
								children: t.title
							}),
							(0, import_jsx_runtime.jsx)(Status, { value: t.status })
						]
					}, t.key)) : (0, import_jsx_runtime.jsx)(Calm, {
						title: "No open work",
						children: "Nothing linked to this project is in motion."
					})
				}), (0, import_jsx_runtime.jsx)(Section$1, {
					title: "Incidents",
					children: f.incidents.length ? f.incidents.map((i) => (0, import_jsx_runtime.jsxs)("div", {
						className: "flex items-center justify-between gap-3 border-b border-border/70 py-2 text-sm last:border-0",
						children: [(0, import_jsx_runtime.jsxs)("span", {
							className: "min-w-0",
							children: [(0, import_jsx_runtime.jsx)("span", {
								className: "font-medium",
								children: i.title
							}), (0, import_jsx_runtime.jsxs)("span", {
								className: "block text-xs text-muted-foreground",
								children: [
									(0, import_jsx_runtime.jsx)("span", {
										className: "font-mono",
										children: i.key
									}),
									" · open ",
									ago(i.started_at)
								]
							})]
						}), (0, import_jsx_runtime.jsx)(Status, { value: i.severity })]
					}, i.key)) : (0, import_jsx_runtime.jsx)(Calm, { title: "No open incidents" })
				})]
			}),
			(0, import_jsx_runtime.jsx)(Section$1, {
				title: "Recent activity",
				children: events.length ? (0, import_jsx_runtime.jsx)(EventList, { events }) : (0, import_jsx_runtime.jsx)(Calm, {
					title: "No events linked yet",
					children: "Events appear when the system records activity for this project."
				})
			})
		] });
	}
	// src/pages/growth.tsx
	var WINDOWS = [
		"24h",
		"72h",
		"7d"
	];
	var isVideoViews = (m) => m.metric === "views" && m.subject.startsWith("youtube:") && WINDOWS.includes(m.window);
	function Videos({ u }) {
		const by = new Map();
		for (const m of u.metrics) {
			if (!isVideoViews(m)) continue;
			const row = by.get(m.subject) ?? {
				subject: m.subject,
				label: m.label || m.subject.slice(8),
				views: {}
			};
			row.views[m.window] ??= m;
			by.set(m.subject, row);
		}
		const rows = [...by.values()].sort((a, b) => (b.views["7d"]?.value ?? b.views["24h"]?.value ?? 0) - (a.views["7d"]?.value ?? a.views["24h"]?.value ?? 0));
		return (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [(0, import_jsx_runtime.jsx)("div", {
			className: "max-lg:hidden",
			children: (0, import_jsx_runtime.jsxs)(Table, { children: [(0, import_jsx_runtime.jsx)(TableHeader, { children: (0, import_jsx_runtime.jsxs)(TableRow, { children: [
				(0, import_jsx_runtime.jsx)(TableHead, { children: "Video" }),
				WINDOWS.map((w) => (0, import_jsx_runtime.jsx)(TableHead, {
					className: cn("text-right", w === "72h" && "max-lg:hidden"),
					children: w
				}, w)),
				(0, import_jsx_runtime.jsx)(TableHead, {
					className: "text-right max-lg:hidden",
					children: "Reported"
				})
			] }) }), (0, import_jsx_runtime.jsx)(TableBody, { children: rows.map((r) => {
				const latest = Object.values(r.views).map((m) => m.observed_at).sort().at(-1);
				const staleCount = Object.values(r.views).filter((m) => isUnverified(m)).length;
				return (0, import_jsx_runtime.jsxs)(TableRow, { children: [
					(0, import_jsx_runtime.jsx)(TableCell, {
						className: "max-w-[420px] truncate font-medium max-sm:max-w-[160px]",
						title: r.label,
						children: r.label
					}),
					WINDOWS.map((w) => (0, import_jsx_runtime.jsx)(TableCell, {
						className: cn("num text-right", w === "72h" && "max-lg:hidden", isUnverified(r.views[w]) && "text-warning"),
						title: r.views[w] ? `${when(r.views[w].observed_at)}${staleSuffix(r.views[w])}` : void 0,
						children: r.views[w] ? fmtNum(r.views[w].value) : (0, import_jsx_runtime.jsx)(Muted, { children: "—" })
					}, w)),
					(0, import_jsx_runtime.jsxs)(TableCell, {
						className: "num text-right text-xs text-muted-foreground max-lg:hidden",
						title: when(latest),
						children: [
							ago(latest),
							" ago",
							staleCount > 0 && (0, import_jsx_runtime.jsxs)("span", {
								className: "block text-warning",
								children: [staleCount, " not verified"]
							})
						]
					})
				] }, r.subject);
			}) })] })
		}), (0, import_jsx_runtime.jsxs)("ul", {
			className: "grid grid-cols-1 gap-2 lg:hidden",
			"aria-label": "Video views by reporting window",
			children: [rows.map((r) => {
				const latest = Object.values(r.views).map((m) => m.observed_at).sort().at(-1);
				const staleCount = Object.values(r.views).filter((m) => isUnverified(m)).length;
				return (0, import_jsx_runtime.jsxs)("li", {
					className: "surface-panel grid gap-3 p-3.5",
					children: [(0, import_jsx_runtime.jsxs)("div", {
						className: "min-w-0",
						children: [(0, import_jsx_runtime.jsx)("h3", {
							className: "text-sm font-medium [overflow-wrap:anywhere]",
							children: r.label
						}), (0, import_jsx_runtime.jsxs)("p", {
							className: "num mt-1 text-xs text-muted-foreground",
							children: [
								"Reported ",
								ago(latest),
								" ago",
								staleCount > 0 && (0, import_jsx_runtime.jsxs)("span", {
									className: "text-warning",
									children: [
										" · ",
										staleCount,
										" not verified"
									]
								})
							]
						})]
					}), (0, import_jsx_runtime.jsx)("dl", {
						className: "grid grid-cols-3 divide-x divide-border/70 border-t border-border/70 pt-2",
						children: WINDOWS.map((w) => (0, import_jsx_runtime.jsxs)("div", {
							className: "grid gap-1 px-2 first:pl-0 last:pr-0",
							children: [(0, import_jsx_runtime.jsx)("dt", {
								className: "text-xs text-muted-foreground",
								children: w
							}), (0, import_jsx_runtime.jsx)("dd", {
								className: cn("num text-sm font-semibold", isUnverified(r.views[w]) && "text-warning"),
								children: r.views[w] ? fmtNum(r.views[w].value) : (0, import_jsx_runtime.jsx)(Muted, { children: "—" })
							})]
						}, w))
					})]
				}, r.subject);
			}), !rows.length && (0, import_jsx_runtime.jsx)("li", { children: (0, import_jsx_runtime.jsx)(Calm, {
				title: "No video readings",
				children: "No views are reported for the selected windows."
			}) })]
		})] });
	}
	function Subscriptions({ u }) {
		const active = reading(u, "active_subscriptions"), added = reading(u, "new_subscriptions", "mtd"), lost = reading(u, "cancellations", "mtd");
		const age = (m) => m ? `${ago(m.observed_at)} ago${staleSuffix(m)} · ${m.source}` : "not reported";
		return (0, import_jsx_runtime.jsxs)("div", {
			className: "grid gap-2",
			children: [(0, import_jsx_runtime.jsxs)("div", {
				className: "grid grid-cols-2 gap-px overflow-hidden rounded-lg border bg-border sm:grid-cols-4",
				children: [
					(0, import_jsx_runtime.jsx)(Stat, {
						label: "Active subscriptions",
						value: active ? fmtNum(active.value) : "—",
						sub: age(active),
						warn: isUnverified(active)
					}),
					(0, import_jsx_runtime.jsx)(Stat, {
						label: "New this month",
						value: added ? fmtNum(added.value) : "—",
						sub: age(added),
						warn: isUnverified(added)
					}),
					(0, import_jsx_runtime.jsx)(Stat, {
						label: "Cancelled this month",
						value: lost ? fmtNum(lost.value) : "—",
						sub: age(lost),
						warn: isUnverified(lost)
					}),
					(0, import_jsx_runtime.jsx)(Stat, {
						label: "Net this month",
						value: added && lost ? `${added.value - lost.value > 0 ? "+" : ""}${fmtNum(added.value - lost.value)}` : "—",
						sub: added && lost ? `new − cancelled${isUnverified(added) || isUnverified(lost) ? " · uses an unverified figure" : ""}` : "needs both figures",
						warn: isUnverified(added) || isUnverified(lost)
					})
				]
			}), (0, import_jsx_runtime.jsx)("p", {
				className: "text-xs text-muted-foreground",
				children: "Subscription readings come from Polar. Missing readings are not treated as zero."
			})]
		});
	}
	function SeerxoFunnel({ u }) {
		const metric = (name, window = "") => reading(u, name, window, "seerxo-backend");
		const signups = metric("signups", "7d"), cohort = metric("activation_cohort", "7d");
		const activated = metric("activated", "7d"), rate = metric("activation_rate", "7d");
		const active = metric("active_users", "7d"), quotaHits = metric("quota_hits", "7d"), paid = metric("paid_users");
		const checkouts = metric("checkout_started", "7d");
		const generated = metric("new_signups_generated", "7d"), failedOnly = metric("new_signups_failed_only", "7d");
		const notTried = signups && generated && failedOnly ? signups.value - generated.value - failedOnly.value : null;
		const age = (m) => m ? `${ago(m.observed_at)} ago${staleSuffix(m)} · ${m.source}` : "not reported";
		const value = (m, percent = false) => m ? percent ? `${fmtNum(m.value * 100)}%` : fmtNum(m.value) : "—";
		return (0, import_jsx_runtime.jsxs)("div", {
			className: "grid gap-2",
			children: [
				(0, import_jsx_runtime.jsxs)("div", {
					className: "grid grid-cols-2 gap-px overflow-hidden rounded-lg border bg-border sm:grid-cols-4",
					children: [
						(0, import_jsx_runtime.jsx)(Stat, {
							label: "Signups · 7d",
							value: value(signups),
							sub: age(signups),
							warn: isUnverified(signups)
						}),
						(0, import_jsx_runtime.jsx)(Stat, {
							label: "Activation cohort · 7d",
							value: value(cohort),
							sub: age(cohort),
							warn: isUnverified(cohort)
						}),
						(0, import_jsx_runtime.jsx)(Stat, {
							label: "Activated · 7d",
							value: value(activated),
							sub: age(activated),
							warn: isUnverified(activated)
						}),
						(0, import_jsx_runtime.jsx)(Stat, {
							label: "Activation rate · 7d",
							value: value(rate, true),
							sub: age(rate),
							warn: isUnverified(rate)
						}),
						(0, import_jsx_runtime.jsx)(Stat, {
							label: "Active users · 7d",
							value: value(active),
							sub: age(active),
							warn: isUnverified(active)
						}),
						(0, import_jsx_runtime.jsx)(Stat, {
							label: "Quota hits · 7d",
							value: value(quotaHits),
							sub: age(quotaHits),
							warn: isUnverified(quotaHits)
						}),
						(0, import_jsx_runtime.jsx)(Stat, {
							label: "Checkout started · 7d",
							value: value(checkouts),
							sub: age(checkouts),
							warn: isUnverified(checkouts)
						}),
						(0, import_jsx_runtime.jsx)(Stat, {
							label: "Paid users",
							value: value(paid),
							sub: age(paid),
							warn: isUnverified(paid)
						})
					]
				}),
				(0, import_jsx_runtime.jsxs)("div", {
					className: "grid grid-cols-1 gap-px overflow-hidden rounded-lg border bg-border sm:grid-cols-3",
					"aria-label": "New signups, last 7 days",
					children: [
						(0, import_jsx_runtime.jsx)(Stat, {
							label: "New signups · got a result",
							value: value(generated),
							sub: age(generated),
							warn: isUnverified(generated)
						}),
						(0, import_jsx_runtime.jsx)(Stat, {
							label: "New signups · only errors",
							value: value(failedOnly),
							sub: age(failedOnly),
							warn: isUnverified(failedOnly) || (failedOnly?.value ?? 0) > 0
						}),
						(0, import_jsx_runtime.jsx)(Stat, {
							label: "New signups · not tried yet",
							value: notTried === null ? "—" : fmtNum(notTried),
							sub: notTried === null ? "needs all three readings" : "signups − result − only errors",
							warn: isUnverified(signups) || isUnverified(generated) || isUnverified(failedOnly)
						})
					]
				}),
				(0, import_jsx_runtime.jsx)("p", {
					className: "text-xs text-muted-foreground",
					children: "Funnel readings are aggregate backend observations. Checkout started counts users who began paying, not purchases. Free → paid conversion is not derived until matching cohort data exists."
				})
			]
		});
	}
	function Trends({ u }) {
		return (0, import_jsx_runtime.jsx)(TrendGrid, { metrics: u.metrics.filter((m) => !isVideoViews(m)).slice(0, 4) });
	}
	function GrowthPage() {
		const d = useData();
		const { go } = useDesk();
		const units = d.portfolio ?? [];
		const measured = units.filter((u) => u.metrics.length);
		const silent = units.filter((u) => !u.metrics.length);
		return (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
			(0, import_jsx_runtime.jsx)(PageHeader, {
				title: "Growth",
				description: "Reported series, per business unit."
			}),
			!Array.isArray(d.portfolio) && (0, import_jsx_runtime.jsx)(Calm, {
				status: (0, import_jsx_runtime.jsx)(Status, { value: "UNKNOWN" }),
				title: "Portfolio unavailable",
				children: "This API version does not report it."
			}),
			Array.isArray(d.portfolio) && !units.length && (0, import_jsx_runtime.jsx)(Calm, {
				title: "No business units recorded",
				children: "Growth shows per unit once one is recorded and reports a series with its source. Nothing is estimated meanwhile."
			}),
			measured.map((u) => (0, import_jsx_runtime.jsx)(Section$1, {
				title: (0, import_jsx_runtime.jsx)("button", {
					className: "inline-flex min-h-6 items-center text-left hover:underline",
					onClick: () => go("project", u.key),
					children: u.name
				}),
				action: (0, import_jsx_runtime.jsxs)("span", { children: [u.latest_at ? `newest reading ${ago(u.latest_at)} ago` : "", dataState(u).stale > 0 && (0, import_jsx_runtime.jsxs)("span", {
					className: "text-warning",
					children: [" · ", dataSummary(u)]
				})] }),
				children: (0, import_jsx_runtime.jsxs)("div", {
					className: "grid gap-4",
					children: [(0, import_jsx_runtime.jsx)(Trends, { u }), u.key === "seerxo" ? (0, import_jsx_runtime.jsxs)("div", {
						className: "grid gap-4",
						children: [(0, import_jsx_runtime.jsx)(SeerxoFunnel, { u }), (0, import_jsx_runtime.jsx)(Subscriptions, { u })]
					}) : u.metrics.some(isVideoViews) ? (0, import_jsx_runtime.jsx)(Videos, { u }) : (0, import_jsx_runtime.jsx)(MetricRows, {
						u,
						limit: 12
					})]
				})
			}, u.key)),
			silent.length > 0 && (0, import_jsx_runtime.jsx)(Section$1, {
				title: "No growth source connected",
				count: silent.length,
				children: (0, import_jsx_runtime.jsxs)("p", {
					className: "text-sm",
					children: [(0, import_jsx_runtime.jsx)("span", {
						className: "font-medium",
						children: silent.map((u) => u.name).join(", ")
					}), (0, import_jsx_runtime.jsx)(Muted, {
						className: "block text-xs",
						children: "No metrics reported: nothing is shown until a source reports with provenance."
					})]
				})
			})
		] });
	}
	// src/components/charts.tsx
	var runConfig = {
		SUCCEEDED: {
			label: "Succeeded",
			color: "var(--chart-1)"
		},
		ESCALATED: {
			label: "Escalated",
			color: "var(--chart-2)"
		},
		FAILED: {
			label: "Failed",
			color: "var(--chart-3)"
		},
		STARTED: {
			label: "In flight",
			color: "var(--chart-4)"
		}
	};
	function RunsChart({ series, height = "h-56" }) {
		const rows = series.map((d) => ({
			...d,
			label: new Date(d.day + "T00:00:00").toLocaleDateString([], {
				month: "short",
				day: "numeric"
			})
		}));
		const total = series.reduce((n, d) => n + d.SUCCEEDED + d.FAILED + d.ESCALATED + d.STARTED, 0);
		const done = series.reduce((n, d) => n + d.SUCCEEDED + d.FAILED + d.ESCALATED, 0);
		const ok = series.reduce((n, d) => n + d.SUCCEEDED, 0);
		if (!total) return (0, import_jsx_runtime.jsx)(Muted, { children: "No agent runs in the last 14 days." });
		return (0, import_jsx_runtime.jsxs)("div", {
			className: "grid gap-2",
			children: [(0, import_jsx_runtime.jsxs)("p", {
				className: "text-xs text-muted-foreground",
				children: [
					(0, import_jsx_runtime.jsx)("b", {
						className: "text-foreground",
						children: total
					}),
					" runs · ",
					(0, import_jsx_runtime.jsxs)("b", {
						className: "text-foreground",
						children: [done ? Math.round(ok / done * 100) : 0, "%"]
					}),
					" success"
				]
			}), (0, import_jsx_runtime.jsx)(ChartContainer, {
				config: runConfig,
				className: cn("aspect-auto w-full", height),
				children: (0, import_jsx_runtime.jsxs)(BarChart, {
					data: rows,
					margin: {
						left: -20,
						right: 4
					},
					children: [
						(0, import_jsx_runtime.jsx)(CartesianGrid, { vertical: false }),
						(0, import_jsx_runtime.jsx)(XAxis, {
							dataKey: "label",
							tickLine: false,
							axisLine: false,
							minTickGap: 16
						}),
						(0, import_jsx_runtime.jsx)(YAxis, {
							allowDecimals: false,
							tickCount: 3,
							tickLine: false,
							axisLine: false,
							width: 40
						}),
						(0, import_jsx_runtime.jsx)(ChartTooltip, { content: (0, import_jsx_runtime.jsx)(ChartTooltipContent, {}) }),
						(0, import_jsx_runtime.jsx)(ChartLegend, { content: (0, import_jsx_runtime.jsx)(ChartLegendContent, {}) }),
						Object.keys(runConfig).map((k, i, all) => (0, import_jsx_runtime.jsx)(Bar, {
							dataKey: k,
							stackId: "runs",
							fill: `var(--color-${k})`,
							radius: i === all.length - 1 ? [
								3,
								3,
								0,
								0
							] : 0,
							maxBarSize: 28,
							isAnimationActive: false
						}, k))
					]
				})
			})]
		});
	}
	// src/pages/automation.tsx
	var MIN = 6e4;
	var HOUR = 60 * MIN;
	var unpack = (x) => ({
		state: x.node,
		tone: x.tone
	});
	var health = (at, now, maxAge) => !at ? "NO_DATA" : now - new Date(at).getTime() <= maxAge ? "HEALTHY" : "STALE";
	var LABEL$1 = {
		HEALTHY: "On schedule",
		STALE: "Late",
		NO_DATA: "No evidence yet"
	};
	var st = (value, label, tone) => ({
		node: (0, import_jsx_runtime.jsx)(Status, {
			value,
			label,
			tone
		}),
		tone
	});
	var fresh = (h) => st(h, LABEL$1[h], h === "HEALTHY" ? "success" : h === "STALE" ? "warning" : "neutral");
	function dataLoop(u) {
		if (!u) return st("NO_DATA", "Not reported", "neutral");
		const { state } = dataState(u);
		return state === "CURRENT" ? st("HEALTHY", "Data current", "success") : state === "PARTIAL" ? st("STALE", dataSummary(u), "warning") : state === "STALE" ? st("STALE", "Data stale", "warning") : state === "UNKNOWN" ? st("UNKNOWN", "Freshness unknown", "warning") : st("NO_DATA", "No data yet", "neutral");
	}
	var flag = (on) => on == null ? (0, import_jsx_runtime.jsx)(Muted, { children: "Not reported" }) : (0, import_jsx_runtime.jsx)(Status, {
		value: on ? "ENABLED" : "DISABLED",
		label: on ? "On" : "Off",
		tone: on ? "warning" : "neutral"
	});
	function reconcilerPresentation(e, generatedAt, paused) {
		const view = reconcilerView(e, serverNow(generatedAt), paused);
		return {
			last: view.last,
			cadence: view.cadence ?? "Not reported",
			detail: view.detail,
			tone: view.tone,
			state: (0, import_jsx_runtime.jsx)(Status, {
				value: view.label,
				tone: view.tone
			})
		};
	}
	function AutomationPage() {
		const d = useData();
		const now = useNow("minute");
		const w = d.worker;
		const reconciled = d.tasks.filter((t) => t.origin?.by === "business-reconciler").map((t) => t.created_at).sort().at(-1) ?? null;
		const reconciler = reconcilerPresentation(d.reconciler_execution, d.generated_at, d.control.agents_paused);
		const youtube = d.portfolio?.find((u) => u.key === "youtube");
		const seerxo = d.portfolio?.find((u) => u.key === "seerxo");
		const backup = d.health.backup;
		const loops = [
			{
				name: "Unattended worker",
				what: "Picks up READY work; idle ticks make no model call",
				cadence: "Continuous",
				last: w?.heartbeat_at ?? null,
				state: (0, import_jsx_runtime.jsx)(Status, { value: w?.status ?? "NO_DATA" }),
				tone: toneOf(w?.status ?? "NO_DATA")
			},
			{
				name: "Watchdog",
				what: "Service, disk and publishing checks; opens incidents",
				cadence: "Every 10 min",
				last: d.health.resources.at,
				...unpack(fresh(health(d.health.resources.at, now, 25 * MIN)))
			},
			{
				name: "Business reconciler",
				cadence: reconciler.cadence,
				last: reconciler.last,
				state: reconciler.state,
				tone: reconciler.tone,
				what: (0, import_jsx_runtime.jsxs)("span", {
					className: "grid gap-0.5",
					children: [
						(0, import_jsx_runtime.jsx)("span", { children: "Turns measured ACTIVE goals into work (runs with the watchdog)" }),
						reconciler.detail && (0, import_jsx_runtime.jsx)("span", {
							className: cn(reconciler.tone === "neutral" ? "text-muted-foreground" : TEXT[reconciler.tone]),
							children: reconciler.detail
						}),
						(0, import_jsx_runtime.jsx)("span", { children: reconciled ? `newest reconciler task in recent work ${ago(reconciled)} ago` : "no reconciler task in recent work" })
					]
				})
			},
			{
				name: "Seerxo revenue sync",
				what: "Polar metrics, read-only. Evidence is the newest reading, not proof of a poll",
				cadence: "Hourly at :17",
				last: d.revenue?.observed_at ?? null,
				...unpack(d.revenue === void 0 ? st("NO_DATA", "Not reported", "neutral") : dataLoop(seerxo && { metrics: seerxo.metrics.filter((m) => m.source === "polar-api") }))
			},
			{
				name: "YouTube metrics",
				what: "Reported by youtube-auto after its runs. Evidence is the newest reading",
				cadence: "Per youtube-auto run",
				last: youtube?.latest_at ?? null,
				...unpack(dataLoop(youtube))
			},
			{
				name: "Backup",
				what: backup ? `Latest ${backup.target} run` : "Off-site backup to R2",
				cadence: "Daily",
				last: backup?.at ?? null,
				...unpack(!backup ? fresh("NO_DATA") : !backup.ok ? st("FAILED", void 0, "danger") : backup.uploaded === false ? st("LOCAL_ONLY", "Local only", "warning") : backup.verified !== true ? st("UNKNOWN", "Off-site proof missing", "warning") : fresh(health(backup.at, now, 30 * HOUR)))
			}
		];
		const count = (t) => loops.filter((l) => l.tone === t).length;
		const missions = (d.improvements?.length ?? 0) > 0;
		const r = d.runtime;
		const runtime = [
			...["claude", "codex"].map((n) => {
				const c = capacity(n, w ?? { status: "NO_DATA" });
				return {
					name: n.charAt(0).toUpperCase() + n.slice(1),
					what: "Subscription login in company-reasoner",
					state: c.health ? (0, import_jsx_runtime.jsx)(Status, {
						value: c.health,
						label: c.health === "AVAILABLE" ? "Available" : c.text
					}) : (0, import_jsx_runtime.jsx)(Muted, { children: "No data yet" })
				};
			}),
			{
				name: "Last task run",
				what: w?.last_run ? `${w.last_run.task} · ${w.last_run.provider}` : "—",
				state: (0, import_jsx_runtime.jsx)("span", {
					className: "text-sm",
					children: w?.last_run ? (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [w.last_run.verdict || w.last_run.status, w.last_run.ended_at && (0, import_jsx_runtime.jsxs)(Muted, { children: [
						" · ",
						ago(w.last_run.ended_at),
						" ago"
					] })] }) : (0, import_jsx_runtime.jsx)(Muted, { children: "None recorded" })
				})
			},
			{
				name: "Live code",
				what: "API · worker commit, database migration",
				state: (0, import_jsx_runtime.jsx)("span", {
					className: "num text-sm",
					children: r ? `${r.api.git_sha?.slice(0, 7) ?? "unknown"} · ${r.worker.git_sha?.slice(0, 7) ?? "unknown"} · ${r.migration.database ?? "unknown"}` : (0, import_jsx_runtime.jsx)(Muted, { children: "Not reported" })
				})
			}
		];
		const gates = [
			{
				name: "Stage C code writes",
				what: "Isolated coder → PR → CI → founder merge",
				state: flag(r?.stage_c_enabled)
			},
			{
				name: "Repository Guardian",
				what: "Scheduled repository findings",
				state: flag(r?.guardian_enabled)
			},
			{
				name: "Autonomous goal planning",
				what: "CEO plans NO_WORK / BEHIND goals without being asked",
				state: flag(r?.reconciler_autonomous_planning)
			},
			{
				name: "Runtime autonomy",
				what: "Stage the worker reports",
				state: (0, import_jsx_runtime.jsx)("span", {
					className: "text-sm",
					children: w?.autonomy ? `Stage ${w.autonomy.stage}` : (0, import_jsx_runtime.jsx)(Muted, { children: "Not reported" })
				})
			},
			{
				name: "Automatic PRs",
				what: "Worker opens pull requests itself",
				state: flag(w?.autonomy && "auto_pr" in w.autonomy ? w.autonomy.auto_pr : null)
			},
			{
				name: "External wait release",
				what: "Release WAITING_EXTERNAL work on evidence",
				state: flag(w?.autonomy?.external_release)
			},
			{
				name: "Merge",
				what: "Founder only, by repository policy; enforcement is not verified by the Desk",
				state: (0, import_jsx_runtime.jsx)(Status, {
					value: "POLICY",
					label: "Founder only",
					tone: "warning"
				})
			},
			{
				name: "Release signing",
				what: "The release gateway auto-signs low-risk (currently docs-only) releases under the founder-signed policy; the founder signs every other release. Not verified by the Desk",
				state: (0, import_jsx_runtime.jsx)(Status, {
					value: "POLICY",
					label: "Gateway: low-risk only",
					tone: "warning"
				})
			},
			{
				name: "Runtime drift",
				what: "Deployed API / worker / schema vs source",
				state: (0, import_jsx_runtime.jsx)("span", {
					className: cn("text-sm", r?.drift.length && "text-warning"),
					children: !r ? (0, import_jsx_runtime.jsx)(Muted, { children: "Not reported" }) : r.drift.length ? r.drift.join(" · ") : (0, import_jsx_runtime.jsx)(Status, {
						value: "NONE",
						label: "None",
						tone: "success"
					})
				})
			}
		];
		return (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
			(0, import_jsx_runtime.jsx)(PageHeader, {
				title: "Automation",
				description: "What runs by itself, and the one switch that stops it.",
				children: (0, import_jsx_runtime.jsx)(KillSwitch, {})
			}),
			(0, import_jsx_runtime.jsx)(FigureStrip, {
				label: "Automation at a glance",
				items: [
					{
						label: "On schedule",
						value: `${count("success") + count("info")} of ${loops.length}`,
						sub: "loops with fresh evidence"
					},
					{
						label: "Need attention",
						value: String(count("warning") + count("danger")),
						tone: count("danger") ? "danger" : count("warning") ? "warning" : void 0,
						sub: count("warning") + count("danger") ? "late, failing or unproven" : "nothing late"
					},
					{
						label: "No evidence",
						value: String(count("neutral")),
						sub: "not reported yet, never assumed healthy"
					},
					{
						label: "Agent execution",
						value: d.control.agents_paused ? "Paused" : "On",
						tone: d.control.agents_paused ? "warning" : void 0,
						sub: d.control.agents_paused ? "paused by you; services keep running" : "kill switch not engaged"
					}
				]
			}),
			(0, import_jsx_runtime.jsx)(Intervention, { loops }),
			missions && (0, import_jsx_runtime.jsx)(DeliveryPanel, {
				items: d.improvements,
				limit: 4,
				expandable: true
			}),
			(0, import_jsx_runtime.jsx)(Section$1, {
				title: "Loops",
				count: loops.length,
				children: (() => {
					const table = (rows, label) => (0, import_jsx_runtime.jsx)(DataRows, {
						label,
						rows,
						rowKey: (l) => l.name,
						titleHead: "Loop",
						title: (l) => l.name,
						desc: (l) => l.what,
						cols: [{
							head: "Expected",
							className: "text-sm text-muted-foreground",
							cell: (l) => l.cadence
						}, {
							head: "Last evidence",
							className: "num text-sm",
							cell: (l) => (0, import_jsx_runtime.jsx)("span", {
								title: l.last ? when(l.last) : void 0,
								children: l.last ? `${ago(l.last)} ago` : (0, import_jsx_runtime.jsx)(Muted, { children: "—" })
							})
						}],
						aside: {
							head: "State",
							cell: (l) => l.state
						}
					});
					const fine = loops.filter((l) => l.tone === "success" || l.tone === "info"), watch = loops.filter((l) => !fine.includes(l));
					return (0, import_jsx_runtime.jsxs)("div", {
						className: "grid min-w-0 gap-3",
						children: [watch.length > 0 ? table(watch, "Loops needing attention") : (0, import_jsx_runtime.jsx)("p", {
							className: "text-sm text-muted-foreground",
							children: "Every loop is on schedule."
						}), fine.length > 0 && (0, import_jsx_runtime.jsx)(Expandable, {
							summary: (0, import_jsx_runtime.jsxs)("span", {
								className: "text-[13px]",
								children: [(0, import_jsx_runtime.jsxs)("span", {
									className: "font-medium",
									children: [
										fine.length,
										" ",
										fine.length === 1 ? "loop" : "loops",
										" on schedule"
									]
								}), (0, import_jsx_runtime.jsxs)(Muted, { children: [" · ", fine.map((l) => l.name).join(", ")] })]
							}),
							children: table(fine, "Loops on schedule")
						})]
					});
				})()
			}),
			(0, import_jsx_runtime.jsxs)(Disclosure, {
				title: "Run history",
				hint: runHint(d.run_series) + (missions ? "" : " · code missions"),
				children: [(0, import_jsx_runtime.jsx)(Outcomes, {}), !missions && (0, import_jsx_runtime.jsx)(DeliveryPanel, { items: d.improvements })]
			}),
			(0, import_jsx_runtime.jsxs)(Disclosure, {
				title: "Technical details",
				hint: "runtime, providers and autonomy gates",
				children: [(0, import_jsx_runtime.jsx)(Section$1, {
					title: "Runtime",
					children: (0, import_jsx_runtime.jsx)(DataRows, {
						label: "Runtime",
						headless: true,
						descColumn: true,
						rows: runtime,
						rowKey: (x) => x.name,
						title: (x) => x.name,
						desc: (x) => x.what,
						aside: {
							head: "State",
							cell: (x) => x.state
						}
					})
				}), (0, import_jsx_runtime.jsxs)(Section$1, {
					title: "Autonomy gates",
					description: "Permission flags reported by the runtime; this page cannot change them. Stage C authority can be withdrawn here; it is granted per task, from the task.",
					action: (0, import_jsx_runtime.jsx)(RevokeStageC, {}),
					children: [(0, import_jsx_runtime.jsx)(DataRows, {
						label: "Autonomy gates",
						headless: true,
						descColumn: true,
						rows: gates,
						rowKey: (x) => x.name,
						title: (x) => x.name,
						desc: (x) => x.what,
						aside: {
							head: "State",
							cell: (x) => x.state
						}
					}), (0, import_jsx_runtime.jsx)("p", {
						className: "mt-3 max-w-3xl rounded-lg border border-border/70 bg-surface/70 px-3.5 py-3 text-[13px] leading-5 text-muted-foreground",
						children: "Stage C runtime readiness, code-writing permission and a completed independently reviewed pilot are separate facts. This read model reports the permission flag above; it does not prove preflight readiness or pilot completion."
					})]
				})]
			})
		] });
	}
	function runHint(series) {
		if (series === void 0) return "run outcomes not reported";
		const n = (k) => series.reduce((t, x) => t + x[k], 0);
		return `14 days: ${n("SUCCEEDED")} succeeded · ${n("FAILED")} failed · ${n("ESCALATED")} escalated`;
	}
	function Outcomes() {
		const series = useData().run_series;
		const sum = (k) => (series ?? []).reduce((n, x) => n + x[k], 0);
		return (0, import_jsx_runtime.jsx)(Panel, {
			title: "Execution outcomes",
			description: "Agent runs, last 14 days",
			children: series === void 0 ? (0, import_jsx_runtime.jsx)(PanelEmpty, {
				title: "Not reported",
				children: "This API version does not report runs."
			}) : (0, import_jsx_runtime.jsxs)("div", {
				className: "grid gap-3 p-4",
				children: [(0, import_jsx_runtime.jsx)("div", {
					className: "grid grid-cols-2 gap-x-6 gap-y-2 sm:grid-cols-4",
					children: [
						[
							"Succeeded",
							sum("SUCCEEDED"),
							"success"
						],
						[
							"Failed",
							sum("FAILED"),
							"danger"
						],
						[
							"Escalated",
							sum("ESCALATED"),
							"warning"
						],
						[
							"Still running",
							sum("STARTED"),
							"info"
						]
					].map(([label, n, tone]) => (0, import_jsx_runtime.jsxs)("div", {
						className: "grid gap-0.5",
						children: [(0, import_jsx_runtime.jsx)("span", {
							className: "eyebrow",
							children: label
						}), (0, import_jsx_runtime.jsx)("span", {
							className: cn("num text-xl leading-7 font-semibold tracking-[-0.03em]", n && tone === "danger" && "text-destructive", n && tone === "warning" && "text-warning"),
							children: n
						})]
					}, label))
				}), (0, import_jsx_runtime.jsx)(RunsChart, {
					series,
					height: "h-40"
				})]
			})
		});
	}
	function Intervention({ loops }) {
		const d = useData();
		const { go } = useDesk();
		const w = d.worker ?? { status: "NO_DATA" };
		const cooling = Object.keys(w.providers ?? {}).filter((p) => {
			const c = capacity(p, w);
			return c.health && !["AVAILABLE", "CREDENTIALS_CONFIGURED"].includes(c.health);
		});
		const failed = d.tasks.filter((t) => t.status === "FAILED").length, blocked = d.tasks.filter((t) => t.status === "BLOCKED").length;
		const awaiting = d.tasks.filter((t) => t.status === "WAITING_APPROVAL").length + d.approvals.length;
		const late = loops.filter((l) => l.tone === "warning" || l.tone === "danger");
		const rows = [
			{
				key: "failed",
				title: "Failed tasks",
				meta: "an agent run ended in failure",
				n: failed,
				tone: "danger",
				go: () => go("tasks", "attention")
			},
			{
				key: "blocked",
				title: "Blocked tasks",
				meta: "cannot continue on their own",
				n: blocked,
				tone: "danger",
				go: () => go("tasks", "attention")
			},
			{
				key: "approval",
				title: "Waiting for your approval",
				meta: "approval records and tasks stopped for a decision",
				n: awaiting,
				tone: "warning",
				go: () => go("approvals")
			},
			{
				key: "providers",
				title: "Providers cooling down",
				meta: cooling.length ? cooling.join(", ") : "quota or rate limit",
				n: cooling.length,
				tone: "warning",
				go: () => go("agents")
			},
			{
				key: "loops",
				title: "Loops late or failing",
				meta: late.length ? late.map((l) => l.name).join(", ") : "every loop on schedule",
				n: late.length,
				tone: "warning",
				go: () => go("automation")
			}
		];
		return (0, import_jsx_runtime.jsx)(Panel, {
			title: "Needs intervention",
			description: "What will not resolve by itself",
			children: rows.map((r) => (0, import_jsx_runtime.jsx)(PanelRow, {
				onClick: r.go,
				className: "items-center py-2.5",
				lead: (0, import_jsx_runtime.jsx)(Dot, { tone: r.n ? r.tone : "neutral" }),
				title: r.title,
				meta: r.meta,
				trail: (0, import_jsx_runtime.jsx)("span", {
					className: cn("num text-[15px] font-semibold", r.n ? r.tone === "danger" ? "text-destructive" : "text-warning" : "text-muted-foreground"),
					children: r.n
				})
			}, r.key))
		});
	}
	function KillSwitch() {
		const [brief, setBrief] = (0, import__desk_react.useState)(null);
		return (0, import_jsx_runtime.jsxs)("div", {
			className: "flex flex-wrap items-center gap-2",
			children: [
				(0, import_jsx_runtime.jsxs)(Button, {
					variant: "outline",
					className: "h-10",
					onClick: () => apiText("/company/brief").then(setBrief, (e) => setBrief(`Brief unavailable: ${e.message}`)),
					children: [(0, import_jsx_runtime.jsx)(FileText, {}), "Company brief"]
				}),
				(0, import_jsx_runtime.jsx)(AgentsSwitch, {}),
				(0, import_jsx_runtime.jsx)(InfoDialog, {
					title: "Company brief",
					open: brief !== null,
					onOpenChange: (o) => !o && setBrief(null),
					children: (0, import_jsx_runtime.jsx)(Pre, { children: brief })
				})
			]
		});
	}
	// src/pages/stage-c.tsx
	var POLL_MS = 3e4;
	var Badge = ({ v, pill }) => (0, import_jsx_runtime.jsx)(Status, {
		value: v.badge,
		label: v.label,
		tone: BADGE_TONE[v.badge],
		pill
	});
	var Sha = ({ s }) => s ? (0, import_jsx_runtime.jsx)("span", {
		className: "font-mono text-xs",
		title: s,
		children: short$1(s)
	}) : (0, import_jsx_runtime.jsx)(Muted, { children: "Not reported" });
	var At = ({ t }) => t ? (0, import_jsx_runtime.jsxs)("span", {
		title: when(t),
		children: [
			when(t),
			" ",
			(0, import_jsx_runtime.jsxs)(Muted, { children: [
				"(",
				ago(t),
				" ago)"
			] })
		]
	}) : (0, import_jsx_runtime.jsx)(Muted, { children: "Not reported" });
	var Note = ({ children }) => (0, import_jsx_runtime.jsx)("p", {
		className: "max-w-3xl rounded-lg border border-border/70 bg-surface/70 px-3.5 py-3 text-[13px] leading-5 text-muted-foreground",
		children
	});
	var STEP = {
		completed: ["Completed", "success"],
		in_progress: ["In progress", "info"],
		failed: ["Failed", "danger"],
		pending: ["Pending", "neutral"],
		unknown: ["Unknown", "warning"],
		not_verified: ["Not verified", "warning"],
		observed: ["Observed", "neutral"]
	};
	function StageCPage() {
		const { lastOk, reload } = useDesk();
		const now = useNow("second");
		const [state, setState] = (0, import__desk_react.useState)(null);
		const [fetchedAt, setFetchedAt] = (0, import__desk_react.useState)(0);
		const [failure, setFailure] = (0, import__desk_react.useState)(null);
		const [loading, setLoading] = (0, import__desk_react.useState)(false);
		const request = (0, import__desk_react.useRef)(0);
		const signedOutReloaded = (0, import__desk_react.useRef)(false);
		const read = (0, import__desk_react.useCallback)(async () => {
			const id = ++request.current;
			setLoading(true);
			try {
				const raw = await api("/stage-c/state");
				if (id !== request.current) return;
				setState(parseStageC(raw));
				setFetchedAt(Date.now());
				setFailure(null);
				signedOutReloaded.current = false;
			} catch (e) {
				if (id !== request.current) return;
				const kind = loadError(e);
				setFailure({
					kind,
					message: e.message
				});
				if (kind === "signed_out") {
					setState(null);
					if (!signedOutReloaded.current) {
						signedOutReloaded.current = true;
						reload();
					}
				} else signedOutReloaded.current = false;
			} finally {
				if (id === request.current) setLoading(false);
			}
		}, [reload]);
		(0, import__desk_react.useEffect)(() => {
			read();
		}, [read, lastOk]);
		(0, import__desk_react.useEffect)(() => {
			const t = setInterval(() => {
				if (!document.hidden) read();
			}, POLL_MS);
			return () => clearInterval(t);
		}, [read]);
		const fresh = state ? readFreshness(state, fetchedAt, now, !!failure) : null;
		const marker = fresh ? freshLabel(fresh) : "";
		const header = (0, import_jsx_runtime.jsx)(PageHeader, {
			title: "Stage C",
			description: "The autonomous coding loop, as the backend reports it. Missing evidence reads unknown, never done.",
			meta: state && (0, import_jsx_runtime.jsxs)("span", {
				className: cn("num", marker && "text-warning"),
				role: "status",
				children: [marker ? `${humanize(marker)} · ` : "", fetchedAt ? `read ${ago(fetchedAt)} ago` : ""]
			}),
			children: (0, import_jsx_runtime.jsxs)(Button, {
				variant: "outline",
				className: "h-11",
				onClick: () => void read(),
				disabled: loading,
				"aria-label": "Refresh Stage C state",
				children: [(0, import_jsx_runtime.jsx)(RefreshCw, { className: cn(loading && "animate-spin") }), "Refresh"]
			})
		});
		if (!state) return (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [header, !failure ? (0, import_jsx_runtime.jsxs)("div", {
			className: "grid gap-3",
			"aria-busy": "true",
			"aria-label": "Loading Stage C state",
			children: [(0, import_jsx_runtime.jsx)(Skeleton, { className: "h-28" }), (0, import_jsx_runtime.jsx)(Skeleton, { className: "h-48" })]
		}) : (0, import_jsx_runtime.jsx)("div", {
			role: "alert",
			children: (0, import_jsx_runtime.jsx)(EmptyState, {
				title: failure.kind === "forbidden" ? "Founder sign-in required" : failure.kind === "unavailable" ? "Not available on this API" : failure.kind === "signed_out" ? "Signed out" : "Stage C state unavailable",
				action: (0, import_jsx_runtime.jsxs)("div", {
					className: "flex flex-wrap justify-center gap-2",
					children: [(0, import_jsx_runtime.jsxs)(Button, {
						variant: "outline",
						className: "h-11",
						onClick: () => void read(),
						children: [(0, import_jsx_runtime.jsx)(RefreshCw, {}), "Try again"]
					}), offerRevokeOnFailure(failure.kind) && (0, import_jsx_runtime.jsx)(RevokeStanding, { onDone: () => void read() })]
				}),
				children: failure.kind === "forbidden" ? "This read is founder only; a Desk token cannot open it." : failure.kind === "unavailable" ? "The deployed API does not serve /stage-c/state yet." : `${failure.message}. Nothing is shown until the API answers; no value is guessed.`
			})
		})] });
		return (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
			header,
			failure && (0, import_jsx_runtime.jsxs)("p", {
				role: "alert",
				className: "text-[13px] text-warning",
				children: [
					"Refresh failed (",
					failure.message,
					"); showing the last read, marked stale."
				]
			}),
			!state.version_ok && (0, import_jsx_runtime.jsx)(Note, { children: "This API reports a contract version this Desk does not know. Fields it could not read show as unknown." }),
			(0, import_jsx_runtime.jsx)(Overview, {
				s: state,
				onChanged: () => void read()
			}),
			(0, import_jsx_runtime.jsx)(StandingPanel, {
				s: state,
				onRevoked: () => void read()
			}),
			(0, import_jsx_runtime.jsx)(Pipeline, { tasks: state.tasks }),
			(0, import_jsx_runtime.jsx)(MetricsPanel, { s: state })
		] });
	}
	function Overview({ s, onChanged }) {
		const rt = s.runtime;
		const running = s.tasks?.filter((t) => t.status === "IN_PROGRESS") ?? null;
		const last = lastReadyPr(s);
		const next = nextAction(s);
		const mode = rt.agents_paused === true ? "Agents paused" : rt.agents_paused === null ? "Not reported" : rt.write_enabled === true ? "Agents running · code-write flag on" : rt.write_enabled === false ? "Agents running · code-write flag off" : "Agents running · code-write flag not reported";
		const grant = (g) => (0, import_jsx_runtime.jsx)(Badge, { v: grantView(g) });
		return (0, import_jsx_runtime.jsx)(Section$1, {
			title: "Autonomy overview",
			description: "Every value as reported; the code-write flag is a permission, not readiness.",
			action: (0, import_jsx_runtime.jsx)(Badge, {
				v: {
					badge: s.state,
					label: humanize(s.state)
				},
				pill: true
			}),
			children: (0, import_jsx_runtime.jsxs)("div", {
				className: "grid gap-4 lg:grid-cols-2",
				children: [(0, import_jsx_runtime.jsx)(Facts, { items: [
					["Next founder action", next ? (0, import_jsx_runtime.jsx)("span", {
						className: "font-medium",
						children: next
					}, "n") : (0, import_jsx_runtime.jsx)(Muted, { children: "No action reported" }, "n")],
					["Blockers", s.blockers === null ? (0, import_jsx_runtime.jsx)(Badge, { v: {
						badge: "UNKNOWN",
						label: "Not reported"
					} }, "b") : s.blockers.length ? (0, import_jsx_runtime.jsx)("ul", {
						className: "grid gap-0.5",
						children: s.blockers.map((b, i) => (0, import_jsx_runtime.jsx)("li", { children: blockerLabel(b) }, `${b}-${i}`))
					}, "b") : (0, import_jsx_runtime.jsx)(Muted, { children: "None reported" }, "b")],
					["One-task grant", (0, import_jsx_runtime.jsxs)("span", {
						className: "flex flex-wrap items-center gap-2",
						children: [grant(s.authorizations.one_task), s.authorizations.one_task?.task_key && (0, import_jsx_runtime.jsx)(TaskKey, { k: s.authorizations.one_task.task_key })]
					}, "o")],
					["Standing grant", grant(s.authorizations.standing)],
					["Running work", running === null ? (0, import_jsx_runtime.jsx)(Badge, { v: {
						badge: "UNKNOWN",
						label: "Not reported"
					} }, "rw") : running.length ? (0, import_jsx_runtime.jsx)("span", {
						className: "flex flex-wrap gap-2",
						children: running.map((t, i) => (0, import_jsx_runtime.jsx)(TaskKey, { k: t.key ?? "unknown key" }, t.key ?? i))
					}, "rw") : (0, import_jsx_runtime.jsx)(Muted, { children: "None" }, "rw")],
					["Last ready / merged PR", last ? (0, import_jsx_runtime.jsx)(PrLink, { number: last.number }, "l") : (0, import_jsx_runtime.jsx)(Muted, { children: "Not reported" }, "l")]
				] }), (0, import_jsx_runtime.jsx)(Facts, { items: [
					["State", (0, import_jsx_runtime.jsx)(Badge, {
						v: {
							badge: s.state,
							label: humanize(s.state)
						},
						pill: true
					}, "s")],
					["Operating mode", mode],
					["Worker heartbeat", (0, import_jsx_runtime.jsx)(Badge, { v: heartbeatView(rt.worker_heartbeat) }, "h")],
					["Worker readiness", (0, import_jsx_runtime.jsx)(Badge, { v: workerReadyView(rt.worker_ready) }, "r")],
					["API commit", (0, import_jsx_runtime.jsx)(Sha, { s: rt.api_sha }, "a")],
					["Worker commit", (0, import_jsx_runtime.jsx)(Sha, { s: rt.worker_sha }, "w")],
					["Reasoner commit", (0, import_jsx_runtime.jsx)(Sha, { s: rt.reasoner_sha }, "rs")],
					["Drift", (0, import_jsx_runtime.jsx)(Badge, { v: driftView(rt) }, "d")],
					["Host acceptance", (0, import_jsx_runtime.jsxs)("span", {
						className: "flex flex-wrap items-center gap-2",
						children: [
							(0, import_jsx_runtime.jsx)(Badge, { v: acceptanceView(rt.acceptance.valid) }),
							(0, import_jsx_runtime.jsx)(Sha, { s: rt.acceptance.source_sha }),
							(0, import_jsx_runtime.jsx)(AcceptHost, {
								rt,
								onDone: onChanged
							})
						]
					}, "ac")],
					["Preflight", (0, import_jsx_runtime.jsxs)("span", {
						className: "flex flex-wrap items-center gap-2",
						children: [
							(0, import_jsx_runtime.jsx)(Badge, { v: preflightView(rt.preflight) }),
							rt.preflight.checked_at && (0, import_jsx_runtime.jsxs)(Muted, { children: [
								"checked ",
								ago(rt.preflight.checked_at),
								" ago"
							] }),
							(0, import_jsx_runtime.jsx)(Sha, { s: rt.preflight.source_sha })
						]
					}, "p")],
					["Merge host", (0, import_jsx_runtime.jsxs)("span", {
						className: "flex flex-wrap items-center gap-2",
						children: [(0, import_jsx_runtime.jsx)(Status, {
							value: s.merge_host.state,
							label: hostLabel(s.merge_host),
							tone: hostTone(s.merge_host),
							className: "whitespace-normal"
						}), (0, import_jsx_runtime.jsx)(Muted, { children: s.merge_host.heartbeat_at ? `heartbeat ${ago(s.merge_host.heartbeat_at)} ago` : "no heartbeat" })]
					}, "mh")],
					["Host facts", (0, import_jsx_runtime.jsx)(Badge, { v: {
						badge: "NOT_VERIFIED",
						label: "Not verified by the API"
					} }, "hf")]
				] })]
			})
		});
	}
	function PrLink({ number }) {
		const href = prHref(number);
		if (!href) return (0, import_jsx_runtime.jsx)(Muted, { children: "No PR number recorded" });
		return (0, import_jsx_runtime.jsxs)("a", {
			href,
			target: "_blank",
			rel: "noopener noreferrer",
			className: "inline-flex min-h-11 items-center gap-1 px-2 font-medium underline-offset-2 hover:underline focus-visible:underline",
			children: [
				"PR #",
				number,
				(0, import_jsx_runtime.jsx)(ExternalLink, {
					className: "size-3",
					"aria-hidden": true
				}),
				(0, import_jsx_runtime.jsx)("span", {
					className: "sr-only",
					children: "(opens GitHub)"
				})
			]
		});
	}
	function StandingPanel({ s, onRevoked }) {
		const g = s.authorizations.standing;
		const revoked = isRevoked(g);
		return (0, import_jsx_runtime.jsx)(Section$1, {
			title: "Standing authorization",
			description: "Issued and renewed on the host by the founder; the Desk can only withdraw it.",
			action: canRevokeStanding(g) ? (0, import_jsx_runtime.jsx)(RevokeStanding, { onDone: onRevoked }) : void 0,
			children: g === null ? (0, import_jsx_runtime.jsx)(PanelEmpty, {
				title: "No standing grant",
				children: "The API explicitly reports no standing authorization."
			}) : g === void 0 ? (0, import_jsx_runtime.jsx)(PanelEmpty, {
				title: "UNKNOWN",
				children: "The API did not report a readable standing grant. Its existence is unknown; Revoke remains available."
			}) : (0, import_jsx_runtime.jsx)(Facts, { items: [
				["Status", (0, import_jsx_runtime.jsx)(Badge, {
					v: grantView(g),
					pill: true
				}, "s")],
				["Revoked", g.revoked === null ? (0, import_jsx_runtime.jsx)(Muted, { children: "Not reported" }, "r") : revoked ? "Yes" : "No"],
				["Source commit", (0, import_jsx_runtime.jsx)(Sha, { s: g.source_sha }, "sha")],
				["Paths", g.paths === null ? (0, import_jsx_runtime.jsx)(Muted, { children: "Not reported" }, "p") : g.paths.length ? (0, import_jsx_runtime.jsx)("ul", {
					className: "grid gap-0.5 font-mono text-xs",
					children: g.paths.map((p) => (0, import_jsx_runtime.jsx)("li", { children: p }, p))
				}, "p") : (0, import_jsx_runtime.jsx)(Muted, { children: "None" }, "p")],
				["Expires", (0, import_jsx_runtime.jsx)(At, { t: g.expires_at }, "e")],
				["Per-day cap", na(g.max_per_day)],
				["Used today", na(g.used_today)],
				["Remaining today", na(g.remaining_today)],
				["Issuer role", humanize(g.issuer)]
			] })
		});
	}
	function Pipeline({ tasks }) {
		return (0, import_jsx_runtime.jsx)(Section$1, {
			title: "Pipeline",
			count: tasks?.length,
			description: "Newest first. CI passing on a PR is not a production deploy; merging and releasing stay with the founder and the release gateway.",
			children: tasks === null ? (0, import_jsx_runtime.jsx)(PanelEmpty, {
				title: "Not reported",
				children: "This API did not report Stage C tasks."
			}) : !tasks.length ? (0, import_jsx_runtime.jsx)(PanelEmpty, {
				title: "No Stage C tasks yet",
				children: "Nothing has run under Stage C."
			}) : (0, import_jsx_runtime.jsx)("div", {
				className: "grid gap-3",
				children: tasks.map((t, i) => (0, import_jsx_runtime.jsx)(TaskCard, { t }, t.key ?? `unknown-${i}`))
			})
		});
	}
	function TaskCard({ t }) {
		const ci = ciView(t);
		return (0, import_jsx_runtime.jsx)(Panel, {
			title: (0, import_jsx_runtime.jsxs)("span", {
				className: "flex flex-wrap items-center gap-2",
				children: [
					t.key ? (0, import_jsx_runtime.jsx)(TaskKey, { k: t.key }) : (0, import_jsx_runtime.jsx)(Muted, { children: "Unknown key" }),
					(0, import_jsx_runtime.jsx)(Status, { value: t.status }),
					t.needs_founder && (0, import_jsx_runtime.jsx)(Status, {
						value: "NEEDS_FOUNDER",
						label: "Needs you",
						tone: "warning"
					})
				]
			}),
			description: t.stage === "ABANDONED" ? "Abandoned" : t.stage === null ? "No lifecycle recorded" : void 0,
			children: (0, import_jsx_runtime.jsxs)("div", {
				className: "grid gap-4 p-4",
				children: [(0, import_jsx_runtime.jsx)("ol", {
					className: "flex flex-wrap gap-x-4 gap-y-2",
					"aria-label": `Pipeline of ${t.key ?? "task"}`,
					children: steps(t).map((x) => {
						const [label, tone] = STEP[x.state];
						return (0, import_jsx_runtime.jsxs)("li", {
							className: "grid gap-0.5 text-[13px]",
							children: [(0, import_jsx_runtime.jsx)("span", {
								className: "font-medium",
								children: x.label
							}), (0, import_jsx_runtime.jsx)(Status, {
								value: x.state,
								label,
								tone,
								live: x.state === "in_progress"
							})]
						}, x.key);
					})
				}), (0, import_jsx_runtime.jsx)(Facts, { items: [
					["Attempts", na(t.attempts)],
					["Repairs", na(t.repairs)],
					["Tests", (0, import_jsx_runtime.jsx)(Badge, { v: testView(t) }, "t")],
					["Independent review", (0, import_jsx_runtime.jsx)(Badge, { v: reviewView(t) }, "r")],
					["Fingerprint", (0, import_jsx_runtime.jsxs)("span", {
						className: "font-mono text-xs",
						title: [t.tested_fingerprint, t.reviewed_fingerprint].filter(Boolean).join(" / ") || void 0,
						children: [
							"tested ",
							short$1(t.tested_fingerprint, 12) ?? "n/a",
							" · reviewed ",
							short$1(t.reviewed_fingerprint, 12) ?? "n/a"
						]
					}, "f")],
					["Pull request", t.pr ? (0, import_jsx_runtime.jsxs)("span", {
						className: "flex flex-wrap items-center gap-2",
						children: [
							(0, import_jsx_runtime.jsx)(PrLink, { number: t.pr.number }),
							(0, import_jsx_runtime.jsx)(Muted, { children: "head" }),
							(0, import_jsx_runtime.jsx)(Sha, { s: t.pr.head_sha })
						]
					}, "pr") : (0, import_jsx_runtime.jsx)(Muted, { children: "Not opened" }, "pr")],
					["CI", (0, import_jsx_runtime.jsxs)("span", {
						className: "flex flex-wrap items-center gap-2",
						children: [(0, import_jsx_runtime.jsx)(Status, {
							value: ci.kind,
							label: ci.label,
							tone: ci.tone
						}), ci.sha && (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [(0, import_jsx_runtime.jsx)(Muted, { children: "on" }), (0, import_jsx_runtime.jsx)(Sha, { s: ci.sha })] })]
					}, "ci")],
					["Last outcome", t.last_outcome ? privacyGateLabel(t.last_outcome) ?? humanize(t.last_outcome) : (0, import_jsx_runtime.jsx)(Muted, { children: "None recorded" }, "o")],
					["Failure", t.failure_category ? (0, import_jsx_runtime.jsx)("span", {
						className: "text-destructive",
						children: privacyGateLabel(t.failure_category) ?? humanize(t.failure_category)
					}, "fc") : (0, import_jsx_runtime.jsx)(Muted, { children: "None recorded" }, "fc")],
					["Updated", (0, import_jsx_runtime.jsx)(At, { t: t.updated_at }, "u")]
				] })]
			})
		});
	}
	function MetricsPanel({ s }) {
		const m = s.metrics;
		return (0, import_jsx_runtime.jsx)(Section$1, {
			title: "Metrics",
			description: "Stage C tasks and attempts are separate counts. n/a means not recorded, never zero.",
			children: (0, import_jsx_runtime.jsxs)("div", {
				className: "grid gap-4",
				children: [
					(0, import_jsx_runtime.jsx)(FigureStrip, {
						label: "Stage C tasks",
						items: [
							{
								label: "Tasks started",
								value: na(m.tasks.started)
							},
							{
								label: "Reached ready to merge",
								value: na(m.tasks.reached_ready_to_merge)
							},
							{
								label: "Stopped",
								value: na(m.tasks.stopped),
								tone: m.tasks.stopped ? "danger" : void 0,
								sub: "blocked or failed"
							},
							{
								label: "In progress",
								value: na(m.tasks.in_progress)
							}
						]
					}),
					(0, import_jsx_runtime.jsx)(FigureStrip, {
						label: "Stage C attempts and cost",
						items: [
							{
								label: "Attempts",
								value: na(m.attempts.total),
								sub: `${na(m.attempts.failed)} failed`
							},
							{
								label: "Model calls",
								value: na(m.model_calls),
								sub: m.minutes === null ? "minutes n/a" : `${m.minutes} min of runs`
							},
							{
								label: "Tokens",
								value: na(m.tokens)
							},
							{
								label: "USD recorded",
								value: na(m.usd_recorded, (n) => `$${n.toFixed(2)}`),
								sub: "excludes subscription cost"
							}
						]
					}),
					(0, import_jsx_runtime.jsxs)("p", {
						className: "text-[13px] text-muted-foreground",
						children: [
							"Quota stops: ",
							na(m.quota_stops),
							" · Abandoned: ",
							na(m.tasks.abandoned),
							m.truncated === true && (0, import_jsx_runtime.jsx)("span", {
								className: "text-warning",
								children: " · counts cover only the newest runs (truncated)"
							})
						]
					})
				]
			})
		});
	}
	// src/lib/agent-state.ts
	function workerHeard(d, now) {
		const w = d.worker;
		if (!w || w.status === "NO_DATA" || w.status === "STALE" || !w.heartbeat_at) return false;
		return now - Date.parse(w.heartbeat_at) <= HEARTBEAT_STALE_MS;
	}
	function agentState(a, d, now) {
		if (a.enabled === false) return {
			value: "DISABLED",
			label: "Disabled",
			tone: "neutral",
			running: false
		};
		if (a.status === "RUNNING" && !workerHeard(d, now)) return {
			value: "UNCONFIRMED",
			label: "Running · not confirmed",
			tone: "warning",
			running: false
		};
		return {
			value: a.status,
			running: a.status === "RUNNING"
		};
	}
	var CALM = [
		"IDLE",
		"SLEEPING",
		"ACTIVE"
	];
	function foldable(a, d, now, open) {
		return !a.current_task && !a.last_error && open === 0 && CALM.includes(agentState(a, d, now).value);
	}
	// src/pages/agents.tsx
	var short = (name) => name.replace(/ Agent$/, "");
	var LANE = [
		"attention",
		"running",
		"review",
		"next",
		"waiting"
	];
	var LABEL = {
		attention: "stopped",
		running: "running",
		review: "in review",
		next: "queued",
		waiting: "waiting outside"
	};
	function workload(tasks, done = tasks.filter((t) => t.status === "DONE").length) {
		const by = (g) => tasks.filter((t) => groupOf(t.status) === g).length;
		const failed = tasks.filter((t) => t.status === "FAILED").length, blocked = tasks.filter((t) => t.status === "BLOCKED").length;
		const approval = tasks.filter((t) => t.status === "WAITING_APPROVAL").length;
		const parts = [
			failed && `${failed} failed`,
			blocked && `${blocked} blocked`,
			approval && `${approval} awaiting approval`,
			...LANE.filter((g) => g !== "attention").map((g) => by(g) && `${by(g)} ${LABEL[g]}`),
			done && `${done} done`
		].filter(Boolean);
		return {
			open: LANE.reduce((n, g) => n + by(g), 0),
			segments: LANE.map((g) => ({
				g,
				n: by(g)
			})).filter((s) => s.n),
			parts
		};
	}
	function AgentLane({ agent, tasks, reportsTo }) {
		const { open } = useDesk();
		const title = agent.current_task?.title;
		const st = agentState(agent, useData(), useNow("minute"));
		const availability = st.value;
		const w = workload(tasks, agent.tasks_done);
		const changed = useChange("agent", agent.key);
		return (0, import_jsx_runtime.jsxs)("button", {
			type: "button",
			onClick: () => open({
				kind: "agent",
				key: agent.key
			}),
			"aria-label": `${short(agent.name)}, ${availability}${title ? `, holding ${title}` : ""}`,
			className: cn(changed && "desk-flash", "group grid w-full min-w-0 gap-x-6 gap-y-4 px-4 py-4 text-left transition-colors duration-150 first:rounded-t-[inherit] last:rounded-b-[inherit] hover:bg-muted/40 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none focus-visible:ring-inset sm:px-5 lg:grid-cols-[minmax(0,13rem)_minmax(0,1fr)_minmax(0,15rem)_minmax(0,9rem)]"),
			children: [
				(0, import_jsx_runtime.jsxs)("span", {
					className: "grid min-w-0 content-start gap-1",
					children: [
						(0, import_jsx_runtime.jsxs)("span", {
							className: "flex min-w-0 items-center gap-2",
							children: [
								(0, import_jsx_runtime.jsx)("span", {
									className: "truncate text-[15px] font-semibold tracking-tight",
									children: short(agent.name)
								}),
								(0, import_jsx_runtime.jsx)(Status, {
									value: availability,
									label: st.label,
									tone: st.tone,
									live: st.running
								}),
								(0, import_jsx_runtime.jsx)(ChangeMark, { c: changed })
							]
						}),
						(0, import_jsx_runtime.jsx)("span", {
							className: "line-clamp-2 text-[13px] leading-5 text-muted-foreground",
							children: agent.role
						}),
						(0, import_jsx_runtime.jsx)("span", {
							className: "text-xs text-muted-foreground",
							children: [agent.team, agent.model_class?.toLowerCase()].filter(Boolean).join(" · ")
						})
					]
				}),
				(0, import_jsx_runtime.jsxs)("span", {
					className: "grid min-w-0 content-start gap-1.5",
					children: [
						(0, import_jsx_runtime.jsx)("span", {
							className: "eyebrow",
							children: "Current work"
						}),
						agent.current_task ? (0, import_jsx_runtime.jsxs)("span", {
							className: "min-w-0 text-[13px] leading-5 [overflow-wrap:anywhere]",
							children: [
								(0, import_jsx_runtime.jsx)(TaskKey, { k: agent.current_task.key }),
								" ",
								(0, import_jsx_runtime.jsx)("span", {
									className: "font-medium",
									children: agent.current_task.title
								}),
								(0, import_jsx_runtime.jsxs)("span", {
									className: "text-muted-foreground",
									children: [" · task ", agent.current_task.status.toLowerCase().replaceAll("_", " ")]
								})
							]
						}) : (0, import_jsx_runtime.jsx)("span", {
							className: "text-[13px] text-muted-foreground",
							children: "No task assigned"
						}),
						agent.last_error && (0, import_jsx_runtime.jsxs)("span", {
							className: "min-w-0 text-xs [overflow-wrap:anywhere]",
							children: [(0, import_jsx_runtime.jsx)("span", {
								className: "text-muted-foreground",
								children: "Last failure "
							}), (0, import_jsx_runtime.jsx)("span", {
								className: "font-mono text-destructive",
								children: agent.last_error
							})]
						})
					]
				}),
				(0, import_jsx_runtime.jsxs)("span", {
					className: "grid min-w-0 content-start gap-1.5",
					children: [
						(0, import_jsx_runtime.jsxs)("span", {
							className: "eyebrow",
							children: [
								"Workload · ",
								w.open,
								" open"
							]
						}),
						w.segments.length ? (0, import_jsx_runtime.jsx)("span", {
							className: "flex h-1.5 overflow-hidden rounded-full bg-border",
							role: "img",
							"aria-label": w.parts.join(", "),
							children: w.segments.map((s) => (0, import_jsx_runtime.jsx)("i", {
								className: DOT[GROUPS.find((x) => x.key === s.g).tone],
								style: { width: `${s.n / w.open * 100}%` }
							}, s.g))
						}) : (0, import_jsx_runtime.jsx)("span", {
							className: "h-1.5 rounded-full bg-border",
							"aria-hidden": true
						}),
						(0, import_jsx_runtime.jsx)("span", {
							className: "text-xs leading-snug text-pretty text-muted-foreground",
							children: w.parts.length ? w.parts.join(" · ") : "No tasks in recent work"
						})
					]
				}),
				(0, import_jsx_runtime.jsxs)("span", {
					className: "grid min-w-0 content-start gap-1 text-xs text-muted-foreground",
					children: [
						(0, import_jsx_runtime.jsxs)("span", { children: [
							(0, import_jsx_runtime.jsx)("span", {
								className: "text-foreground/80",
								children: "Last run"
							}),
							" ",
							agent.last_run ? `${ago(agent.last_run)} ago` : "not recorded"
						] }),
						(0, import_jsx_runtime.jsxs)("span", { children: [
							(0, import_jsx_runtime.jsx)("span", {
								className: "text-foreground/80",
								children: "Last success"
							}),
							" ",
							agent.last_success ? `${ago(agent.last_success)} ago` : "not recorded"
						] }),
						(0, import_jsx_runtime.jsxs)("span", {
							className: "truncate",
							children: [
								(0, import_jsx_runtime.jsx)("span", {
									className: "text-foreground/80",
									children: "Reports to"
								}),
								" ",
								reportsTo
							]
						}),
						(0, import_jsx_runtime.jsxs)("span", {
							className: "mt-1 flex items-center gap-1 text-muted-foreground transition-colors group-hover:text-foreground",
							children: ["Open", (0, import_jsx_runtime.jsx)(ArrowUpRight, { className: "size-3" })]
						})
					]
				})
			]
		});
	}
	function Organisation({ agents }) {
		const name = (k) => short(agents.find((a) => a.key === k)?.name ?? k);
		const top = agents.filter((a) => a.reports_to === "founder");
		const under = (k) => agents.filter((a) => a.reports_to === k);
		const loose = agents.filter((a) => a.reports_to !== "founder" && !agents.some((m) => m.key === a.reports_to));
		return (0, import_jsx_runtime.jsxs)("section", {
			"aria-label": "Reporting lines",
			className: "flex flex-wrap items-center gap-x-2 gap-y-1.5 rounded-xl border bg-card px-4 py-2.5 text-[13px]",
			children: [
				(0, import_jsx_runtime.jsx)("span", {
					className: "eyebrow mr-1",
					children: "Reporting"
				}),
				(0, import_jsx_runtime.jsx)("span", {
					className: "font-medium",
					children: "Founder"
				}),
				top.map((t) => (0, import_jsx_runtime.jsxs)("span", {
					className: "contents",
					children: [
						(0, import_jsx_runtime.jsx)(ChevronRight, {
							"aria-hidden": true,
							className: "size-3.5 text-muted-foreground/60"
						}),
						(0, import_jsx_runtime.jsx)("span", {
							className: "font-medium",
							children: name(t.key)
						}),
						under(t.key).length > 0 && (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [(0, import_jsx_runtime.jsx)(ChevronRight, {
							"aria-hidden": true,
							className: "size-3.5 text-muted-foreground/60"
						}), (0, import_jsx_runtime.jsx)("span", {
							className: "text-muted-foreground",
							children: under(t.key).map((a) => name(a.key)).join(", ")
						})] })
					]
				}, t.key)),
				loose.length > 0 && (0, import_jsx_runtime.jsxs)("span", {
					className: "text-muted-foreground",
					children: ["· no recorded manager: ", loose.map((a) => name(a.key)).join(", ")]
				})
			]
		});
	}
	function Providers() {
		const w = useData().worker;
		if (!w?.providers || !Object.keys(w.providers).length) return (0, import_jsx_runtime.jsx)("p", {
			className: "text-xs text-muted-foreground",
			children: "Provider capacity is not reported by this API."
		});
		return (0, import_jsx_runtime.jsxs)("section", {
			"aria-label": "Model providers",
			className: "flex flex-wrap items-center gap-x-5 gap-y-1.5 rounded-xl border bg-card px-4 py-2.5 text-[13px]",
			children: [(0, import_jsx_runtime.jsx)("span", {
				className: "eyebrow",
				children: "Providers"
			}), Object.keys(w.providers).sort().map((name) => {
				const c = capacity(name, w);
				return (0, import_jsx_runtime.jsxs)("span", {
					className: "flex min-w-0 max-w-full flex-wrap items-center gap-x-2 gap-y-0.5",
					children: [(0, import_jsx_runtime.jsx)("span", {
						className: "font-medium capitalize",
						children: name
					}), (0, import_jsx_runtime.jsx)(Status, {
						value: c.health ?? "UNKNOWN",
						label: c.text,
						className: "min-w-0 shrink whitespace-normal [overflow-wrap:anywhere]",
						tone: c.health === "AVAILABLE" ? "success" : c.health === "CREDENTIALS_CONFIGURED" ? "neutral" : "warning"
					})]
				}, name);
			})]
		});
	}
	function AgentsPage() {
		const d = useData();
		const now = useNow("minute");
		const n = (s) => d.agents.filter((a) => s === "RUNNING" ? agentState(a, d, now).running : a.status === s).length;
		const name = (key) => key ? short(d.agents.find((a) => a.key === key)?.name ?? key) : "—";
		const mine = (a) => d.tasks.filter((t) => t.agent === a.key);
		const calm = (a) => foldable(a, d, now, workload(mine(a)).open);
		const busy = d.agents.filter((a) => !calm(a)), quiet = d.agents.filter(calm);
		const lanes = (list, label) => (0, import_jsx_runtime.jsx)("section", {
			"aria-label": label,
			className: "panel grid min-w-0 grid-cols-1 divide-y divide-border/70",
			children: list.map((agent) => (0, import_jsx_runtime.jsx)(AgentLane, {
				agent,
				tasks: mine(agent),
				reportsTo: agent.reports_to === "founder" ? "Founder" : name(agent.reports_to)
			}, agent.key))
		});
		return (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
			(0, import_jsx_runtime.jsx)(PageHeader, {
				title: "Agents",
				description: "The autonomous workforce: what each agent holds, its workload and what last failed."
			}),
			d.agents.length > 0 && (0, import_jsx_runtime.jsx)(FigureStrip, {
				label: "Agents at a glance",
				items: [
					{
						label: "Running now",
						value: String(n("RUNNING")),
						sub: n("RUNNING") ? "executing a task" : "none executing; not a health signal"
					},
					{
						label: "Waiting",
						value: String(n("WAITING") + n("NEEDS_APPROVAL")),
						tone: n("NEEDS_APPROVAL") ? "warning" : void 0,
						sub: "on review, approval or input"
					},
					{
						label: "Blocked or failed",
						value: String(n("BLOCKED") + n("FAILED") + n("STALLED")),
						tone: n("BLOCKED") + n("FAILED") + n("STALLED") ? "danger" : void 0,
						sub: n("BLOCKED") + n("FAILED") + n("STALLED") ? "cannot continue on its own" : "none stopped"
					},
					{
						label: "Idle with work",
						value: String(d.agents.filter((a) => ["SLEEPING", "IDLE"].includes(a.status) && a.current_task).length),
						tone: d.agents.some((a) => ["SLEEPING", "IDLE"].includes(a.status) && a.current_task) ? "warning" : void 0,
						sub: "holds a task but is not running it"
					}
				]
			}),
			d.agents.length > 0 && (0, import_jsx_runtime.jsxs)("div", {
				className: "grid min-w-0 grid-cols-1 gap-2 xl:grid-cols-2",
				children: [(0, import_jsx_runtime.jsx)(Organisation, { agents: d.agents }), (0, import_jsx_runtime.jsx)(Providers, {})]
			}),
			!d.agents.length ? (0, import_jsx_runtime.jsx)(Calm, {
				title: "No agents synced",
				children: "The registry has not been synced to the database yet."
			}) : (0, import_jsx_runtime.jsxs)("div", {
				className: "grid min-w-0 gap-3",
				children: [busy.length > 0 ? lanes(busy, "Agents with work") : (0, import_jsx_runtime.jsx)("p", {
					className: "text-sm text-muted-foreground",
					children: "No agent holds open work or has a recorded failure."
				}), quiet.length > 0 && (0, import_jsx_runtime.jsx)(Expandable, {
					summary: (0, import_jsx_runtime.jsxs)("span", {
						className: "text-[13px]",
						children: [(0, import_jsx_runtime.jsxs)("span", {
							className: "font-medium",
							children: [
								quiet.length,
								" ",
								quiet.length === 1 ? "agent" : "agents",
								" with nothing open"
							]
						}), (0, import_jsx_runtime.jsxs)(Muted, { children: [" · ", quiet.map((a) => short(a.name)).join(", ")] })]
					}),
					children: lanes(quiet, "Agents with nothing open")
				})]
			})
		] });
	}
	// src/pages/control.tsx
	function IncidentsPage() {
		const d = useData();
		const unit = (k) => d.portfolio?.find((u) => u.key === k)?.name ?? k;
		const sev = (s) => d.incidents.filter((i) => i.severity === s).length;
		return (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
			(0, import_jsx_runtime.jsx)(PageHeader, {
				title: "Incidents",
				description: "Production problems, business impact first."
			}),
			(d.incidents.length > 0 || d.worker?.status === "HEALTHY") && (0, import_jsx_runtime.jsx)(FigureStrip, {
				label: "Incidents at a glance",
				items: [
					{
						label: "Open",
						value: String(d.incidents.length),
						tone: d.incidents.length ? "warning" : void 0,
						sub: d.incidents.length ? "recorded and unresolved" : "none recorded"
					},
					{
						label: "SEV0–1",
						value: String(sev("SEV0") + sev("SEV1")),
						tone: sev("SEV0") + sev("SEV1") ? "danger" : void 0,
						sub: "highest severity"
					},
					{
						label: "Lower severity",
						value: String(d.incidents.length - sev("SEV0") - sev("SEV1")),
						sub: "SEV2 and below"
					}
				]
			}),
			d.incidents.length ? (0, import_jsx_runtime.jsx)("div", {
				className: cn("grid grid-cols-1 gap-4", d.incidents.length > 1 ? "xl:grid-cols-2" : "max-w-3xl"),
				children: d.incidents.map((i) => (0, import_jsx_runtime.jsxs)("article", {
					className: "grid min-w-0 content-start gap-4 rounded-xl border bg-card p-5 shadow-xs [overflow-wrap:anywhere]",
					children: [
						(0, import_jsx_runtime.jsxs)("header", {
							className: "grid gap-1",
							children: [
								(0, import_jsx_runtime.jsxs)("div", {
									className: "flex items-center justify-between gap-3",
									children: [(0, import_jsx_runtime.jsx)("span", {
										className: cn("text-[11px] font-semibold tracking-[0.06em] uppercase", ["SEV0", "SEV1"].includes(i.severity) ? "text-destructive" : "text-warning"),
										children: i.severity
									}), (0, import_jsx_runtime.jsx)("span", {
										className: "max-w-[60%] text-right font-mono text-xs text-muted-foreground",
										children: i.key
									})]
								}),
								(0, import_jsx_runtime.jsx)("h3", {
									className: "text-[15px] leading-snug font-semibold",
									children: i.title
								}),
								(0, import_jsx_runtime.jsxs)("p", {
									className: "text-sm text-muted-foreground",
									children: [
										unit(i.business_unit) ?? "No business unit linked",
										i.service && ` · ${i.service}`,
										" · open ",
										ago(i.started_at)
									]
								})
							]
						}),
						i.description && (0, import_jsx_runtime.jsxs)("div", {
							className: "grid gap-1",
							children: [(0, import_jsx_runtime.jsx)("span", {
								className: "text-xs text-muted-foreground",
								children: "Impact"
							}), (0, import_jsx_runtime.jsx)("p", {
								className: "text-sm",
								children: (0, import_jsx_runtime.jsx)(ClampText, { children: i.description })
							})]
						}),
						(0, import_jsx_runtime.jsx)(Facts, { items: [
							["Status", humanize(i.status)],
							["Root cause", i.root_cause ? (0, import_jsx_runtime.jsx)(ClampText, { children: i.root_cause }, "root-cause") : "Not yet identified"],
							["Detected by", i.detected_by],
							["Started", when(i.started_at)],
							["Founder notified", i.founder_notified ? "Yes" : "No"]
						] })
					]
				}, i.key))
			}) : d.worker?.status === "NO_DATA" || !d.worker ? (0, import_jsx_runtime.jsx)(EmptyState, {
				icon: (0, import_jsx_runtime.jsx)(ShieldCheck, {}),
				title: "No incidents recorded, not verified",
				children: "The watchdog has not reported, so an empty list is not proof that production is healthy."
			}) : (0, import_jsx_runtime.jsx)(EmptyState, {
				icon: (0, import_jsx_runtime.jsx)(ShieldCheck, {}),
				title: "No active incidents",
				children: "Production problems recorded by the Company OS appear here."
			})
		] });
	}
	// src/components/ui/tabs.tsx
	function Tabs({ className, orientation = "horizontal", ...props }) {
		return (0, import_jsx_runtime.jsx)(Tabs$1.Root, {
			"data-slot": "tabs",
			"data-orientation": orientation,
			className: cn("group/tabs flex gap-2 data-horizontal:flex-col", className),
			...props
		});
	}
	var tabsListVariants = cva("group/tabs-list inline-flex w-fit items-center justify-center rounded-lg p-[3px] text-muted-foreground group-data-horizontal/tabs:h-8 group-data-vertical/tabs:h-fit group-data-vertical/tabs:flex-col data-[variant=line]:rounded-none", {
		variants: { variant: {
			default: "bg-muted",
			line: "gap-1 bg-transparent"
		} },
		defaultVariants: { variant: "default" }
	});
	function TabsList({ className, variant = "default", ...props }) {
		return (0, import_jsx_runtime.jsx)(Tabs$1.List, {
			"data-slot": "tabs-list",
			"data-variant": variant,
			className: cn(tabsListVariants({ variant }), className),
			...props
		});
	}
	function TabsTrigger({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)(Tabs$1.Trigger, {
			"data-slot": "tabs-trigger",
			className: cn("relative inline-flex h-[calc(100%-1px)] flex-1 items-center justify-center gap-1.5 rounded-md border border-transparent px-1.5 py-0.5 text-sm font-medium whitespace-nowrap text-foreground/75 transition-all group-data-vertical/tabs:w-full group-data-vertical/tabs:justify-start hover:text-foreground focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-1 focus-visible:outline-ring disabled:pointer-events-none disabled:opacity-50 has-data-[icon=inline-end]:pr-1 has-data-[icon=inline-start]:pl-1 dark:text-muted-foreground dark:hover:text-foreground group-data-[variant=default]/tabs-list:data-active:shadow-sm group-data-[variant=line]/tabs-list:data-active:shadow-none [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4", "group-data-[variant=line]/tabs-list:bg-transparent group-data-[variant=line]/tabs-list:data-active:bg-transparent dark:group-data-[variant=line]/tabs-list:data-active:border-transparent dark:group-data-[variant=line]/tabs-list:data-active:bg-transparent", "data-active:bg-background data-active:text-foreground dark:data-active:border-input dark:data-active:bg-input/30 dark:data-active:text-foreground", "after:absolute after:bg-foreground after:opacity-0 after:transition-opacity group-data-horizontal/tabs:after:inset-x-0 group-data-horizontal/tabs:after:bottom-[-5px] group-data-horizontal/tabs:after:h-0.5 group-data-vertical/tabs:after:inset-y-0 group-data-vertical/tabs:after:-right-1 group-data-vertical/tabs:after:w-0.5 group-data-[variant=line]/tabs-list:data-active:after:opacity-100", className),
			...props
		});
	}
	function TabsContent({ className, ...props }) {
		return (0, import_jsx_runtime.jsx)(Tabs$1.Content, {
			"data-slot": "tabs-content",
			className: cn("flex-1 rounded-sm text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring/60", className),
			...props
		});
	}
	// src/pages/memory.tsx
	function parseFacts(md) {
		return md.split(/\n(?=## )/).filter((p) => p.startsWith("## ")).map((part) => {
			const [head, ...rest] = part.split("\n");
			const body = rest.join("\n");
			const yaml = /```ya?ml\n([\s\S]*?)```/.exec(body)?.[1] ?? "";
			const fields = [];
			for (const line of yaml.split("\n")) {
				const kv = /^([a-z_]+):\s*(.*)$/i.exec(line);
				if (kv) fields.push([kv[1].replaceAll("_", " "), kv[2]]);
				else if (line.trim() && fields.length) fields[fields.length - 1][1] += " " + line.trim();
			}
			const prose = body.replace(/```[\s\S]*?```/g, "").replace(/^---$/gm, "").replace(/\*\*(.+?)\*\*/g, "$1").replace(/`([^`]+)`/g, "$1").trim();
			return {
				title: head.replace(/^## /, ""),
				fields,
				prose
			};
		});
	}
	function MemoryPage() {
		const [memory, setMemory] = (0, import__desk_react.useState)(null);
		const [q, setQ] = (0, import__desk_react.useState)("");
		const [error, setError] = (0, import__desk_react.useState)(null);
		const [attempt, setAttempt] = (0, import__desk_react.useState)(0);
		const [tab, setTab] = (0, import__desk_react.useState)(null);
		const tabs = memory ? [
			[
				"decisions",
				"Decisions",
				memory.decisions.length
			],
			[
				"learnings",
				"Learnings",
				memory.learnings.length
			],
			[
				"permanent",
				"Permanent",
				memory.permanent ? parseFacts(memory.permanent).length : 0
			],
			[
				"notes",
				"Notebooks",
				memory.notes.length
			]
		] : [];
		(0, import__desk_react.useEffect)(() => {
			api("/desk/memory").then(checkMemory).then(setMemory).catch((e) => {
				setError(e.message);
				toast.error(e.message);
			});
		}, [attempt]);
		const hit = (o) => !q || JSON.stringify(o).toLowerCase().includes(q.toLowerCase());
		const none = (msg) => (0, import_jsx_runtime.jsx)(Calm, { children: q ? "Nothing matches the search." : msg });
		const grid = "panel grid grid-cols-1 [&_p]:max-w-3xl divide-y divide-border/70 px-4 sm:px-5 [overflow-wrap:anywhere]";
		const first = tabs.find(([, , n]) => n > 0)?.[0] ?? "decisions";
		return (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [(0, import_jsx_runtime.jsx)(PageHeader, {
			title: "Memory",
			description: "Decisions, learnings, permanent facts and agent notebooks."
		}), error ? (0, import_jsx_runtime.jsxs)("div", {
			role: "alert",
			className: "panel grid justify-items-start gap-2 px-4 py-5",
			children: [
				(0, import_jsx_runtime.jsx)("span", {
					className: "flex items-center gap-2 text-sm font-medium",
					children: (0, import_jsx_runtime.jsx)(Status, {
						value: "failed",
						tone: "danger",
						label: "Memory could not be loaded"
					})
				}),
				(0, import_jsx_runtime.jsxs)("p", {
					className: "text-[13px] text-muted-foreground",
					children: [error, ". Nothing is shown rather than an empty list."]
				}),
				(0, import_jsx_runtime.jsxs)(Button, {
					size: "sm",
					variant: "outline",
					onClick: () => {
						setError(null);
						setAttempt((n) => n + 1);
					},
					children: [(0, import_jsx_runtime.jsx)(RefreshCw, {}), "Try again"]
				})
			]
		}) : !memory ? (0, import_jsx_runtime.jsxs)("div", {
			className: "grid gap-4",
			"aria-busy": "true",
			"aria-label": "Loading memory",
			children: [
				(0, import_jsx_runtime.jsx)(Skeleton, { className: "h-[92px] rounded-xl" }),
				(0, import_jsx_runtime.jsx)(Skeleton, { className: "h-10 w-80" }),
				(0, import_jsx_runtime.jsx)(Skeleton, { className: "h-40 rounded-xl" })
			]
		}) : (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [(0, import_jsx_runtime.jsx)(FigureStrip, {
			label: "Memory at a glance",
			items: tabs.map(([v, label, n]) => ({
				label,
				value: String(n),
				onClick: () => setTab(v),
				sub: {
					decisions: "settled by the founder",
					learnings: "lessons from runs",
					permanent: "facts never re-asked",
					notes: "agent working notes"
				}[v]
			}))
		}), (0, import_jsx_runtime.jsxs)(Tabs, {
			value: tab ?? first,
			onValueChange: setTab,
			className: "min-w-0 gap-4",
			children: [
				(0, import_jsx_runtime.jsxs)("div", {
					className: "flex w-full min-w-0 flex-wrap items-center justify-between gap-3",
					children: [(0, import_jsx_runtime.jsx)(TabsList, {
						className: "h-auto min-w-0 max-w-full justify-start overflow-x-auto [scrollbar-width:none]",
						children: tabs.map(([v, label, n]) => (0, import_jsx_runtime.jsxs)(TabsTrigger, {
							value: v,
							className: "shrink-0",
							children: [label, (0, import_jsx_runtime.jsx)("span", {
								className: "num ml-1.5 text-xs text-muted-foreground",
								children: n
							})]
						}, v))
					}), (0, import_jsx_runtime.jsx)(Input, {
						type: "search",
						value: q,
						onChange: (e) => setQ(e.target.value),
						placeholder: "Search memory",
						"aria-label": "Search memory",
						className: "w-64 max-sm:w-full"
					})]
				}),
				(0, import_jsx_runtime.jsx)(TabsContent, {
					value: "decisions",
					tabIndex: -1,
					children: memory.decisions.filter(hit).length ? (0, import_jsx_runtime.jsx)("div", {
						className: grid,
						children: memory.decisions.filter(hit).map((x) => {
							const body = (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
								(0, import_jsx_runtime.jsx)("p", {
									className: "text-sm",
									children: x.decision
								}),
								x.reason && (0, import_jsx_runtime.jsx)("p", {
									className: "text-sm text-muted-foreground",
									children: x.reason
								}),
								(0, import_jsx_runtime.jsxs)("p", {
									className: "text-xs text-muted-foreground",
									children: [x.approved_by ? `Approved by ${x.approved_by} · ` : "", when(x.created_at)]
								})
							] });
							const head = (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
								(0, import_jsx_runtime.jsx)("span", {
									className: "shrink-0 font-mono text-xs text-muted-foreground",
									children: x.key
								}),
								(0, import_jsx_runtime.jsx)("span", {
									className: "min-w-0 flex-1 truncate font-medium",
									children: x.title
								}),
								(0, import_jsx_runtime.jsx)(Status, {
									value: x.status,
									className: "max-sm:hidden"
								})
							] });
							return q ? (0, import_jsx_runtime.jsxs)("article", {
								className: "grid gap-2 py-4",
								children: [(0, import_jsx_runtime.jsx)("div", {
									className: "flex min-w-0 items-center gap-3",
									children: head
								}), body]
							}, x.key) : (0, import_jsx_runtime.jsx)(Expandable, {
								summary: head,
								children: body
							}, x.key);
						})
					}) : none("No decisions recorded.")
				}),
				(0, import_jsx_runtime.jsx)(TabsContent, {
					value: "learnings",
					tabIndex: -1,
					children: memory.learnings.filter(hit).length ? (0, import_jsx_runtime.jsx)("div", {
						className: grid,
						children: memory.learnings.filter(hit).map((l) => {
							const body = (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
								(0, import_jsx_runtime.jsx)("p", {
									className: "text-sm text-muted-foreground",
									children: l.lesson
								}),
								(0, import_jsx_runtime.jsx)("div", {
									className: "flex flex-wrap items-center gap-2",
									children: (0, import_jsx_runtime.jsx)(Chips, { items: l.tags })
								}),
								l.status === "CANDIDATE" && (0, import_jsx_runtime.jsx)(ApproveLearning, {
									id: l.id,
									title: l.title,
									lesson: l.lesson,
									onDone: () => setAttempt((a) => a + 1)
								})
							] });
							const head = (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
								(0, import_jsx_runtime.jsx)("span", {
									className: "min-w-0 flex-1 truncate font-medium",
									children: l.title
								}),
								l.status === "CANDIDATE" && (0, import_jsx_runtime.jsx)(Status, {
									value: "CANDIDATE",
									label: "Candidate",
									tone: "warning"
								}),
								(0, import_jsx_runtime.jsx)("span", {
									className: "shrink-0 text-xs text-muted-foreground max-sm:hidden",
									children: when(l.created_at)
								})
							] });
							return q ? (0, import_jsx_runtime.jsxs)("article", {
								className: "grid gap-2 py-4",
								children: [(0, import_jsx_runtime.jsx)("div", {
									className: "flex min-w-0 items-center gap-3",
									children: head
								}), body]
							}, l.id) : (0, import_jsx_runtime.jsx)(Expandable, {
								summary: head,
								children: body
							}, l.id);
						})
					}) : none("No learnings recorded.")
				}),
				(0, import_jsx_runtime.jsx)(TabsContent, {
					value: "permanent",
					tabIndex: -1,
					children: !memory.permanent ? (0, import_jsx_runtime.jsx)(Calm, { children: "PERMANENT_FACTS.md is not available on this server." }) : (() => {
						const facts = parseFacts(memory.permanent).filter(hit);
						return facts.length ? (0, import_jsx_runtime.jsx)("div", {
							className: grid,
							children: facts.map((f) => {
								const body = (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [f.fields.length > 0 && (0, import_jsx_runtime.jsx)(Facts, { items: f.fields }), f.prose && (0, import_jsx_runtime.jsx)("p", {
									className: "text-sm whitespace-pre-line text-muted-foreground",
									children: f.prose
								})] });
								const head = (0, import_jsx_runtime.jsx)("span", {
									className: "min-w-0 flex-1 truncate font-medium",
									children: f.title
								});
								return q ? (0, import_jsx_runtime.jsxs)("article", {
									className: "grid gap-2 py-4",
									children: [(0, import_jsx_runtime.jsx)("h3", {
										className: "font-semibold",
										children: f.title
									}), body]
								}, f.title) : (0, import_jsx_runtime.jsx)(Expandable, {
									summary: head,
									children: body
								}, f.title);
							})
						}) : none("No permanent facts recorded.");
					})()
				}),
				(0, import_jsx_runtime.jsx)(TabsContent, {
					value: "notes",
					tabIndex: -1,
					children: memory.notes.filter(hit).length ? (0, import_jsx_runtime.jsx)("div", {
						className: grid,
						children: memory.notes.filter(hit).map((n) => (0, import_jsx_runtime.jsxs)("article", {
							className: "grid gap-2 py-4",
							children: [
								(0, import_jsx_runtime.jsx)("p", {
									className: "text-sm",
									children: n.note
								}),
								(0, import_jsx_runtime.jsxs)("p", {
									className: "text-xs text-muted-foreground",
									children: [
										"Seen ×",
										n.refs,
										" · last ",
										when(n.last_seen_at),
										" · ",
										n.promoted ? "promoted" : "not promoted"
									]
								}),
								(0, import_jsx_runtime.jsx)(Chips, { items: n.tags })
							]
						}, n.note))
					}) : none("No notebook entries.")
				})
			]
		})] })] });
	}
	// src/App.tsx
	var SECTION_ICON = {
		home: House,
		work: Layers,
		system: Gauge
	};
	var PAGE_ICON = {
		overview: House,
		approvals: SquareCheckBig,
		projects: Briefcase,
		project: Briefcase,
		growth: TrendingUp,
		finance: Wallet,
		tasks: SquareKanban,
		agents: Bot,
		automation: Repeat,
		"stage-c": GitPullRequest,
		incidents: OctagonAlert,
		activity: Activity,
		health: HeartPulse,
		memory: Brain
	};
	var MOD = /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘" : "Ctrl";
	function useCounts() {
		const { data } = useDesk();
		const needs = Array.isArray(data?.needs_you) ? data.needs_you.length : void 0;
		const critical = !!data?.needs_you?.some((n) => n.level === "critical");
		const stuck = data?.tasks.filter((t) => ["BLOCKED", "FAILED"].includes(t.status)).length;
		const tab = { incidents: data?.incidents.length };
		const section = {
			home: [
				needs ?? (data ? "?" : void 0),
				critical,
				"need you"
			],
			work: [
				stuck || void 0,
				false,
				"stuck"
			],
			system: [
				data?.incidents.length || void 0,
				false,
				"open incidents"
			]
		};
		if (needs) tab.approvals = needs;
		return {
			tab,
			section
		};
	}
	function Mark({ className }) {
		return (0, import_jsx_runtime.jsxs)("span", {
			"aria-hidden": true,
			className: cn("relative grid size-7 shrink-0 place-items-center rounded-[8px] bg-foreground text-[12px] font-bold tracking-tight text-background", className),
			children: ["S", (0, import_jsx_runtime.jsx)("span", { className: "absolute -top-0.5 -right-0.5 size-2 rounded-full bg-brand ring-2 ring-sidebar" })]
		});
	}
	function AppSidebar({ onCreate }) {
		const { data, route, go } = useDesk();
		const { setOpenMobile } = useSidebar();
		const { section: count } = useCounts();
		const now = useNow("minute");
		const nav = (page) => {
			go(page);
			setOpenMobile(false);
		};
		return (0, import_jsx_runtime.jsxs)(Sidebar, {
			collapsible: "offcanvas",
			children: [
				(0, import_jsx_runtime.jsxs)(SidebarHeader, {
					className: "gap-4 px-3 pt-4 pb-2",
					children: [(0, import_jsx_runtime.jsxs)("div", {
						className: "flex items-center gap-2.5 px-1.5",
						children: [(0, import_jsx_runtime.jsx)(Mark, {}), (0, import_jsx_runtime.jsxs)("div", {
							className: "min-w-0 leading-tight",
							children: [(0, import_jsx_runtime.jsx)("div", {
								className: "truncate text-[13px] font-semibold tracking-tight",
								children: "Seerxo"
							}), (0, import_jsx_runtime.jsx)("div", {
								className: "truncate text-[11px] text-muted-foreground",
								children: "Company OS"
							})]
						})]
					}), data && (0, import_jsx_runtime.jsxs)(Button, {
						variant: "outline",
						className: "h-10 justify-start gap-2 bg-background px-3 text-[13px] font-medium shadow-xs",
						onClick: () => {
							setOpenMobile(false);
							onCreate();
						},
						children: [
							(0, import_jsx_runtime.jsx)(Plus, { className: "size-4" }),
							"New task",
							(0, import_jsx_runtime.jsx)(Kbd, {
								className: "ml-auto h-5 text-[10px]",
								children: "C"
							})
						]
					})]
				}),
				(0, import_jsx_runtime.jsx)(SidebarContent, {
					className: "gap-0 px-2 pt-1",
					children: (0, import_jsx_runtime.jsx)("nav", {
						"aria-label": "Sections",
						className: "grid gap-0.5",
						children: (0, import_jsx_runtime.jsx)(SidebarMenu, {
							className: "gap-px",
							children: SECTIONS.map((sec) => {
								const Icon = SECTION_ICON[sec.key];
								const here = sectionOf(route.page).key === sec.key;
								const [n, hot, what] = count[sec.key] ?? [];
								return (0, import_jsx_runtime.jsxs)(SidebarMenuItem, { children: [(0, import_jsx_runtime.jsx)(SidebarMenuButton, {
									asChild: true,
									isActive: here,
									className: cn("h-10 gap-2.5 px-2.5 text-[14px] text-sidebar-foreground/70 transition-colors duration-150 hover:bg-sidebar-accent/70 hover:text-sidebar-foreground", "data-active:bg-sidebar-accent data-active:font-medium data-active:text-sidebar-foreground"),
									children: (0, import_jsx_runtime.jsxs)("a", {
										href: `#/${sec.home}`,
										onClick: () => setOpenMobile(false),
										"aria-current": here ? "page" : void 0,
										children: [
											(0, import_jsx_runtime.jsx)(Icon, { className: cn("size-4", here ? "text-brand" : "text-muted-foreground") }),
											(0, import_jsx_runtime.jsx)("span", { children: sec.label }),
											!!n && (0, import_jsx_runtime.jsxs)("span", {
												className: "sr-only",
												children: [
													", ",
													n,
													" ",
													what
												]
											})
										]
									})
								}), !!n && (0, import_jsx_runtime.jsx)(SidebarMenuBadge, {
									"aria-hidden": true,
									className: cn("num top-2.5 rounded-full px-1.5 text-[11px] font-medium text-muted-foreground", hot && "bg-destructive/10 text-destructive"),
									children: n
								})] }, sec.key);
							})
						})
					})
				}),
				(0, import_jsx_runtime.jsx)(SidebarFooter, {
					className: "gap-1 border-t border-sidebar-border px-2 py-3",
					children: data ? (() => {
						const checks = systemChecks(data, now), h = healthSummary(checks);
						return (0, import_jsx_runtime.jsxs)("button", {
							type: "button",
							onClick: () => nav("health"),
							"aria-label": `Company health: ${h.text}. Open System status`,
							className: "flex h-9 w-full items-center gap-2 rounded-md px-2.5 text-left text-[13px] transition-colors hover:bg-sidebar-accent/70",
							children: [
								(0, import_jsx_runtime.jsx)(Dot, { tone: h.tone }),
								(0, import_jsx_runtime.jsx)("span", {
									className: "min-w-0 truncate",
									children: h.open.length ? `${h.open.length} of ${checks.length} checks not verified` : h.text
								}),
								(0, import_jsx_runtime.jsx)("span", {
									className: "ml-auto text-xs text-muted-foreground",
									children: "Status"
								})
							]
						});
					})() : (0, import_jsx_runtime.jsx)(Skeleton, { className: "h-9 w-full" })
				})
			]
		});
	}
	function MobileNav() {
		const { route, go } = useDesk();
		const { section: count } = useCounts();
		const active = sectionOf(route.page).key;
		return (0, import_jsx_runtime.jsx)("nav", {
			"aria-label": "Sections",
			className: "fixed inset-x-0 bottom-0 z-30 border-t bg-background/95 pb-[env(safe-area-inset-bottom)] backdrop-blur-xl lg:hidden",
			children: (0, import_jsx_runtime.jsx)("ul", {
				className: "grid grid-cols-3",
				children: SECTIONS.map((s) => {
					const Icon = SECTION_ICON[s.key];
					const on = active === s.key;
					const [n, hot, what] = count[s.key] ?? [];
					return (0, import_jsx_runtime.jsx)("li", { children: (0, import_jsx_runtime.jsxs)("button", {
						onClick: () => go(s.home),
						"aria-current": on ? "page" : void 0,
						className: cn("relative flex h-[58px] w-full flex-col items-center justify-center gap-1 text-[11px] font-medium transition-colors duration-150 focus-visible:z-10 focus-visible:outline-2 focus-visible:outline-offset-[-3px] focus-visible:outline-ring", on ? "text-foreground" : "text-muted-foreground"),
						children: [
							(0, import_jsx_runtime.jsx)(Icon, {
								className: cn("size-[19px]", on && "text-brand"),
								strokeWidth: on ? 2.2 : 1.8
							}),
							s.label,
							!!n && (0, import_jsx_runtime.jsxs)("span", {
								className: cn("num absolute top-1.5 left-[calc(50%+6px)] min-w-4 rounded-full bg-muted px-1 text-[10px] leading-4 font-semibold", hot && "bg-destructive text-white"),
								children: [n, (0, import_jsx_runtime.jsxs)("span", {
									className: "sr-only",
									children: [" ", what]
								})]
							})
						]
					}) }, s.key);
				})
			})
		});
	}
	function CommandPalette({ open, setOpen, onCreate, onShortcuts, t }) {
		const { data, go, open: openDetail, reload, sent } = useDesk();
		const [text, setText] = (0, import__desk_react.useState)("");
		const returnFocus = useReturnFocus();
		const { focusDraft } = useDraft();
		const handedOff = (0, import__desk_react.useRef)(false);
		const closeFocus = (e) => {
			if (handedOff.current) {
				handedOff.current = false;
				e.preventDefault();
				focusDraft();
			} else returnFocus(e);
		};
		const run = (fn) => {
			setOpen(false);
			setText("");
			fn();
		};
		const instruction = text.trim();
		const q = instruction.toLowerCase();
		const hit = (...xs) => !q || xs.some((x) => x?.toLowerCase().includes(q));
		const pages = SECTIONS.flatMap((s) => (s.tabs.length ? s.tabs : [s.home]).map((p) => ({
			page: p,
			section: s
		}))).filter((i) => hit(PAGE_LABEL[i.page], pageTitle(i.page), i.page, i.section.label));
		const units = (data?.portfolio ?? []).filter((u) => q && hit(u.name, u.key));
		const agents = (data?.agents ?? []).filter((a) => q && hit(a.name, a.key, a.role));
		const actions = [
			...data ? [{
				key: "create",
				label: "New task",
				icon: ListPlus,
				hint: "C",
				fn: onCreate
			}] : [],
			{
				key: "refresh",
				label: "Refresh data",
				icon: RefreshCw,
				hint: "",
				fn: reload
			},
			{
				key: "keys",
				label: "Keyboard shortcuts",
				icon: Keyboard,
				hint: "?",
				fn: onShortcuts
			},
			...THEMES.filter((x) => x.value !== t.theme).map((x) => ({
				key: `theme-${x.value}`,
				label: `Theme: ${x.label}`,
				icon: x.icon,
				hint: "",
				fn: () => t.setTheme(x.value)
			}))
		].filter((a) => hit(a.label, "theme mode dark light"));
		const tasks = (data?.tasks ?? []).filter((t) => hit(t.key, t.title)).slice(0, q ? 20 : 5);
		const status = (key) => data?.tasks.find((t) => t.key === key)?.status;
		const matches = pages.length + units.length + agents.length + tasks.length;
		return (0, import_jsx_runtime.jsx)(CommandDialog, {
			onCloseAutoFocus: closeFocus,
			open,
			onOpenChange: (o) => {
				setOpen(o);
				if (!o) setText("");
			},
			title: "Command",
			description: "Find anything, create a task or instruct the CEO",
			className: "top-[14dvh] sm:max-w-[620px]",
			children: (0, import_jsx_runtime.jsxs)(Command, {
				loop: true,
				shouldFilter: false,
				className: "p-0",
				children: [
					(0, import_jsx_runtime.jsx)(CommandInput, {
						value: text,
						onValueChange: setText,
						placeholder: "Search, or write an instruction for the CEO…"
					}),
					(0, import_jsx_runtime.jsxs)(CommandList, {
						className: "max-h-[min(440px,58dvh)] px-1.5 pb-1.5",
						children: [
							!!data?.tasks_truncated && (0, import_jsx_runtime.jsxs)("p", {
								role: "status",
								className: "px-3 py-2 text-xs text-muted-foreground",
								children: [
									"Task search excludes ",
									data.tasks_truncated,
									" older closed tasks."
								]
							}),
							(0, import_jsx_runtime.jsx)(CommandEmpty, {
								className: "px-4 py-8 text-[13px] text-muted-foreground",
								children: instruction.length < 3 ? "No matches. Keep typing to write an instruction for the CEO." : "No matches."
							}),
							data && instruction.length >= 3 && !matches && (0, import_jsx_runtime.jsx)(InstructGroup, {
								instruction,
								run: (fn) => {
									handedOff.current = true;
									run(fn);
								}
							}),
							!q && !!sent.length && (0, import_jsx_runtime.jsx)(CommandGroup, {
								heading: "Your recent commands",
								children: sent.map((c) => (0, import_jsx_runtime.jsxs)(CommandItem, {
									value: `sent-${c.key}`,
									onSelect: () => run(() => openDetail({
										kind: "task",
										key: c.key
									})),
									children: [
										(0, import_jsx_runtime.jsx)(Send, {}),
										(0, import_jsx_runtime.jsx)("span", {
											className: "min-w-0 flex-1 truncate",
											children: c.text
										}),
										(0, import_jsx_runtime.jsx)("span", {
											className: "font-mono text-[11px] text-muted-foreground max-sm:hidden",
											children: c.key
										}),
										(0, import_jsx_runtime.jsx)(CommandTrack, {
											l: commandLifecycle(status(c.key), true),
											compact: true
										})
									]
								}, c.key))
							}),
							!!pages.length && (0, import_jsx_runtime.jsx)(CommandGroup, {
								heading: "Go to",
								children: pages.map(({ page, section }) => {
									const Icon = PAGE_ICON[page];
									return (0, import_jsx_runtime.jsxs)(CommandItem, {
										value: `go-${page}`,
										onSelect: () => run(() => go(page)),
										children: [
											(0, import_jsx_runtime.jsx)(Icon, {}),
											pageTitle(page),
											section.label !== pageTitle(page) && (0, import_jsx_runtime.jsxs)("span", {
												className: "text-xs text-muted-foreground",
												children: ["in ", section.label]
											}),
											page === section.home && (0, import_jsx_runtime.jsxs)(CommandShortcut, { children: ["G ", section.shortcut.toUpperCase()] })
										]
									}, page);
								})
							}),
							!!units.length && (0, import_jsx_runtime.jsx)(CommandGroup, {
								heading: "Business units",
								children: units.map((u) => (0, import_jsx_runtime.jsxs)(CommandItem, {
									value: `unit-${u.key}`,
									onSelect: () => run(() => go("project", u.key)),
									children: [
										(0, import_jsx_runtime.jsx)(Briefcase, {}),
										u.name,
										(0, import_jsx_runtime.jsx)("span", {
											className: "flex flex-1 justify-end",
											children: (0, import_jsx_runtime.jsx)(Status, { value: u.status })
										})
									]
								}, u.key))
							}),
							!!agents.length && (0, import_jsx_runtime.jsx)(CommandGroup, {
								heading: "Agents",
								children: agents.map((a) => (0, import_jsx_runtime.jsxs)(CommandItem, {
									value: `agent-${a.key}`,
									onSelect: () => run(() => openDetail({
										kind: "agent",
										key: a.key
									})),
									children: [
										(0, import_jsx_runtime.jsx)(Bot, {}),
										a.name,
										(0, import_jsx_runtime.jsx)("span", {
											className: "flex flex-1 justify-end",
											children: (0, import_jsx_runtime.jsx)(Status, { value: a.status })
										})
									]
								}, a.key))
							}),
							!!actions.length && (0, import_jsx_runtime.jsx)(CommandGroup, {
								heading: "Actions",
								children: actions.map(({ key, label, icon: Icon, hint, fn }) => (0, import_jsx_runtime.jsxs)(CommandItem, {
									value: `act-${key}`,
									onSelect: () => run(fn),
									children: [
										(0, import_jsx_runtime.jsx)(Icon, {}),
										label,
										hint && (0, import_jsx_runtime.jsx)(CommandShortcut, { children: hint })
									]
								}, key))
							}),
							!!tasks.length && (0, import_jsx_runtime.jsx)(CommandGroup, {
								heading: q ? "Tasks" : "Recent tasks",
								children: tasks.map((t) => (0, import_jsx_runtime.jsxs)(CommandItem, {
									value: `task-${t.key}`,
									onSelect: () => run(() => openDetail({
										kind: "task",
										key: t.key
									})),
									children: [
										(0, import_jsx_runtime.jsx)(FileText, {}),
										(0, import_jsx_runtime.jsx)("span", {
											className: "w-[72px] shrink-0 font-mono text-[11px] text-muted-foreground",
											children: t.key
										}),
										(0, import_jsx_runtime.jsx)("span", {
											className: "min-w-0 flex-1 truncate",
											children: t.title
										}),
										(0, import_jsx_runtime.jsx)(Status, { value: t.status })
									]
								}, t.key))
							}),
							data && instruction.length >= 3 && matches > 0 && (0, import_jsx_runtime.jsx)(InstructGroup, {
								instruction,
								run: (fn) => {
									handedOff.current = true;
									run(fn);
								}
							})
						]
					}),
					(0, import_jsx_runtime.jsxs)("div", {
						className: "flex items-center gap-3 border-t px-3.5 py-2 text-[11px] text-muted-foreground max-sm:hidden",
						children: [
							(0, import_jsx_runtime.jsxs)("span", {
								className: "whitespace-nowrap",
								children: [(0, import_jsx_runtime.jsx)(Kbd, { children: "↵" }), " select"]
							}),
							(0, import_jsx_runtime.jsxs)("span", {
								className: "whitespace-nowrap",
								children: [
									(0, import_jsx_runtime.jsx)(Kbd, { children: "↑" }),
									" ",
									(0, import_jsx_runtime.jsx)(Kbd, { children: "↓" }),
									" move"
								]
							}),
							(0, import_jsx_runtime.jsxs)("span", {
								className: "whitespace-nowrap",
								children: [(0, import_jsx_runtime.jsx)(Kbd, { children: "esc" }), " close"]
							}),
							(0, import_jsx_runtime.jsx)("span", {
								className: "ml-auto min-w-0 truncate text-right",
								children: "Instructions become a READY task for the CEO; nothing runs immediately."
							})
						]
					})
				]
			})
		});
	}
	function InstructGroup({ instruction, run }) {
		const { go } = useDesk();
		const { setDraft } = useDraft();
		return (0, import_jsx_runtime.jsx)(CommandGroup, {
			heading: "Instruct the CEO",
			children: (0, import_jsx_runtime.jsxs)(CommandItem, {
				value: "instruct",
				onSelect: () => run(() => {
					setDraft((cur) => handOff(cur, instruction));
					go("overview");
				}),
				children: [
					(0, import_jsx_runtime.jsx)(Sparkles, { className: "text-brand" }),
					(0, import_jsx_runtime.jsxs)("span", {
						className: "min-w-0 flex-1 truncate",
						children: [
							"Write “",
							instruction,
							"” as an instruction"
						]
					}),
					(0, import_jsx_runtime.jsx)("span", {
						className: "text-xs text-muted-foreground max-sm:hidden",
						children: "review, then send from Home"
					}),
					(0, import_jsx_runtime.jsx)(CornerDownLeft, { className: "size-3.5! text-muted-foreground" })
				]
			})
		});
	}
	var THEMES = [
		{
			value: "system",
			label: "System",
			icon: Monitor
		},
		{
			value: "light",
			label: "Light",
			icon: Sun
		},
		{
			value: "dark",
			label: "Dark",
			icon: Moon
		}
	];
	function ThemeToggle({ t }) {
		const i = THEMES.findIndex((x) => x.value === t.theme);
		const Current = THEMES[i].icon;
		const next = THEMES[(i + 1) % 3];
		return (0, import_jsx_runtime.jsxs)(Tooltip$1, { children: [(0, import_jsx_runtime.jsx)(TooltipTrigger, {
			asChild: true,
			children: (0, import_jsx_runtime.jsx)("button", {
				className: "grid size-10 place-items-center rounded-lg text-muted-foreground transition-colors duration-150 hover:bg-muted hover:text-foreground",
				"aria-label": `Theme: ${THEMES[i].label}. Switch to ${next.label}`,
				onClick: () => t.setTheme(next.value),
				children: (0, import_jsx_runtime.jsx)(Current, { className: "size-4" })
			})
		}), (0, import_jsx_runtime.jsxs)(TooltipContent, { children: [
			"Theme: ",
			THEMES[i].label,
			" · switch to ",
			next.label
		] })] });
	}
	function Freshness() {
		const { lastOk, loading, error, reload } = useDesk();
		const stale = useStale();
		const link = useLink();
		const label = link === "offline" ? "Offline" : !lastOk ? error ? "Unavailable" : "Loading" : stale ? `Stale · ${ago(lastOk)}` : link === "live" ? "Live" : link === "reconnecting" || link === "connecting" ? "Reconnecting" : `Updated ${ago(lastOk)} ago`;
		const tone = link === "offline" ? "danger" : !lastOk ? error ? "danger" : "neutral" : stale ? "warning" : link === "live" ? "success" : "neutral";
		const tip = link === "offline" ? "No network: nothing shown is current." : !lastOk ? "Waiting for the first read" : link === "live" ? `Live: the server announces every committed change. Last read ${new Date(lastOk).toLocaleTimeString()}.` : link === "polling" ? "The live stream is not available from this API; the Desk re-reads every 30s." : link === "reconnecting" || link === "connecting" ? "The live stream dropped; reconnecting. Shown data is from the last read." : link === "stale" ? "The live stream is silent or the server cannot read state; shown data may be outdated." : "No network: nothing shown is current.";
		return (0, import_jsx_runtime.jsxs)(Tooltip$1, { children: [(0, import_jsx_runtime.jsx)(TooltipTrigger, {
			asChild: true,
			children: (0, import_jsx_runtime.jsxs)("button", {
				onClick: reload,
				disabled: loading,
				"aria-live": "polite",
				"aria-label": `Data ${label}. Read again now`,
				className: cn("num flex h-10 items-center gap-2 rounded-lg px-2 text-xs text-muted-foreground transition-colors duration-150 hover:bg-muted hover:text-foreground", tone === "warning" && "text-warning", tone === "danger" && "text-destructive"),
				children: [loading && link !== "live" ? (0, import_jsx_runtime.jsx)(RefreshCw, { className: "size-3 animate-spin" }) : (0, import_jsx_runtime.jsx)("span", {
					className: cn("size-1.5 rounded-full", DOT[tone], link === "live" && "desk-pulse"),
					"aria-hidden": true
				}), (0, import_jsx_runtime.jsx)("span", {
					className: "max-sm:hidden",
					children: label
				})]
			})
		}), (0, import_jsx_runtime.jsx)(TooltipContent, { children: tip })] });
	}
	function useNewVersion() {
		const [fresh, setFresh] = (0, import__desk_react.useState)(false);
		(0, import__desk_react.useEffect)(() => {
			const mine = document.querySelector("meta[name=\"desk-build\"]")?.content;
			if (!mine) return;
			const check = async () => {
				if (document.hidden) return;
				try {
					const html = await (await fetch(location.pathname, { cache: "no-store" })).text();
					const live = /<meta name="desk-build" content="([0-9a-f]+)"/.exec(html)?.[1];
					if (live && live !== mine) setFresh(true);
				} catch {}
			};
			const id = setInterval(check, 3e5);
			document.addEventListener("visibilitychange", check);
			check();
			return () => {
				clearInterval(id);
				document.removeEventListener("visibilitychange", check);
			};
		}, []);
		return fresh;
	}
	var Banner = ({ tone = "neutral", icon, children, action }) => (0, import_jsx_runtime.jsxs)("div", {
		role: "status",
		className: cn("flex flex-wrap items-center gap-x-2.5 gap-y-1 rounded-xl border px-3.5 py-2.5 text-[13px] [&>svg]:size-4 [&>svg]:shrink-0", tone === "warning" ? "border-warning/25 bg-warning/[0.06] [&>svg]:text-warning" : "bg-surface [&>svg]:text-muted-foreground"),
		children: [
			icon,
			(0, import_jsx_runtime.jsx)("span", {
				className: "min-w-0 flex-1",
				children
			}),
			action
		]
	});
	function Banners() {
		const { data, lastOk, error, online, go } = useDesk();
		const stale = useStale();
		const fresh = useNewVersion();
		return (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [
			fresh && (0, import_jsx_runtime.jsx)(Banner, {
				icon: (0, import_jsx_runtime.jsx)(RefreshCw, {}),
				action: (0, import_jsx_runtime.jsx)(Button, {
					size: "sm",
					variant: "outline",
					className: "h-8",
					onClick: () => location.reload(),
					children: "Reload"
				}),
				children: (0, import_jsx_runtime.jsx)("b", {
					className: "font-medium",
					children: "A new version of the Desk is available."
				})
			}),
			!online && (0, import_jsx_runtime.jsxs)(Banner, {
				tone: "warning",
				icon: (0, import_jsx_runtime.jsx)(WifiOff, {}),
				children: [
					(0, import_jsx_runtime.jsx)("b", {
						className: "font-medium",
						children: "You are offline."
					}),
					" ",
					(0, import_jsx_runtime.jsx)("span", {
						className: "text-muted-foreground",
						children: "Company data is hidden until the connection and sign-in return."
					})
				]
			}),
			data?.control.agents_paused && (0, import_jsx_runtime.jsxs)(Banner, {
				tone: "warning",
				icon: (0, import_jsx_runtime.jsx)(ShieldCheck, {}),
				action: (0, import_jsx_runtime.jsx)(Button, {
					size: "sm",
					variant: "outline",
					className: "h-8",
					onClick: () => go("automation"),
					children: "Automation"
				}),
				children: [
					(0, import_jsx_runtime.jsx)("b", {
						className: "font-medium",
						children: "Agent execution paused."
					}),
					" ",
					(0, import_jsx_runtime.jsx)("span", {
						className: "text-muted-foreground",
						children: "Queued work will not start. Serving infrastructure is unchanged."
					})
				]
			}),
			online && stale && lastOk && (0, import_jsx_runtime.jsxs)(Banner, {
				tone: "warning",
				icon: (0, import_jsx_runtime.jsx)(RefreshCw, {}),
				children: [
					(0, import_jsx_runtime.jsx)("b", {
						className: "font-medium text-warning",
						children: "Showing last known data"
					}),
					" ",
					(0, import_jsx_runtime.jsxs)("span", {
						className: "text-muted-foreground",
						children: [
							"from ",
							new Date(lastOk).toLocaleTimeString(),
							".",
							error && ` Refresh failed: ${error}`
						]
					})
				]
			})
		] });
	}
	function SectionTabs() {
		const { route, go } = useDesk();
		const { tab: count } = useCounts();
		const tabs = sectionOf(route.page).tabs;
		if (!tabs.includes(route.page)) return null;
		return (0, import_jsx_runtime.jsx)("nav", {
			"aria-label": "Section pages",
			className: "-mx-4 -mt-1 overflow-x-auto border-b px-4 [scrollbar-width:none] md:-mx-8 md:px-8",
			children: (0, import_jsx_runtime.jsx)("ul", {
				className: "flex gap-5",
				children: tabs.map((p) => (0, import_jsx_runtime.jsx)("li", { children: (0, import_jsx_runtime.jsxs)("button", {
					onClick: () => go(p),
					"aria-current": route.page === p ? "page" : void 0,
					className: cn("relative flex h-11 items-center gap-1.5 text-[13px] whitespace-nowrap transition-colors duration-150", route.page === p ? "font-medium text-foreground after:absolute after:inset-x-0 after:-bottom-px after:h-0.5 after:rounded-full after:bg-foreground" : "text-muted-foreground hover:text-foreground"),
					children: [PAGE_LABEL[p], count[p] ? (0, import_jsx_runtime.jsx)("span", {
						className: "num text-[11px] text-muted-foreground",
						children: count[p]
					}) : null]
				}) }, p))
			})
		});
	}
	function Main() {
		const { data, error, route, reload, online } = useDesk();
		if (!online) return (0, import_jsx_runtime.jsxs)("div", {
			role: "status",
			className: "grid max-w-md gap-3 py-16",
			children: [
				(0, import_jsx_runtime.jsx)(WifiOff, { className: "size-6 text-warning" }),
				(0, import_jsx_runtime.jsx)("h1", {
					className: "text-lg font-semibold",
					children: "Connection unavailable"
				}),
				(0, import_jsx_runtime.jsx)("p", {
					className: "text-sm text-muted-foreground",
					children: "Company data and actions are unavailable offline. Reconnect and sign in to refresh."
				})
			]
		});
		if (!data) return error ? (0, import_jsx_runtime.jsxs)("div", {
			role: "alert",
			className: "grid max-w-md gap-3 py-16",
			children: [
				(0, import_jsx_runtime.jsx)("span", {
					className: "grid size-9 place-items-center rounded-lg bg-destructive/10 text-destructive",
					children: (0, import_jsx_runtime.jsx)(OctagonAlert, { className: "size-4" })
				}),
				(0, import_jsx_runtime.jsx)("h1", {
					className: "text-lg font-semibold tracking-tight",
					children: "The Founder Desk API is not answering"
				}),
				(0, import_jsx_runtime.jsxs)("p", {
					className: "text-[13px] text-muted-foreground [overflow-wrap:anywhere]",
					children: [error, ". Nothing is shown until the API answers; no value is guessed."]
				}),
				(0, import_jsx_runtime.jsx)("div", { children: (0, import_jsx_runtime.jsxs)(Button, {
					size: "sm",
					variant: "outline",
					onClick: reload,
					children: [(0, import_jsx_runtime.jsx)(RefreshCw, {}), "Try again"]
				}) })
			]
		}) : (0, import_jsx_runtime.jsx)(LoadingPage, {});
		switch (route.page) {
			case "approvals": return (0, import_jsx_runtime.jsx)(ApprovalsPage, {});
			case "projects": return (0, import_jsx_runtime.jsx)(ProjectsPage, {});
			case "project": return (0, import_jsx_runtime.jsx)(ProjectDetail, { unitKey: route.key ?? "" });
			case "finance": return (0, import_jsx_runtime.jsx)(FinancePage, {});
			case "growth": return (0, import_jsx_runtime.jsx)(GrowthPage, {});
			case "tasks": return (0, import_jsx_runtime.jsx)(TasksPage, {});
			case "automation": return (0, import_jsx_runtime.jsx)(AutomationPage, {});
			case "stage-c": return (0, import_jsx_runtime.jsx)(StageCPage, {});
			case "agents": return (0, import_jsx_runtime.jsx)(AgentsPage, {});
			case "incidents": return (0, import_jsx_runtime.jsx)(IncidentsPage, {});
			case "activity": return (0, import_jsx_runtime.jsx)(ActivityPage, {});
			case "health": return (0, import_jsx_runtime.jsx)(HealthPage, {});
			case "memory": return (0, import_jsx_runtime.jsx)(MemoryPage, {});
			default: return (0, import_jsx_runtime.jsx)(Overview$1, {});
		}
	}
	var SHORTCUTS = [
		[[MOD, "K"], "Search, navigate or instruct the CEO"],
		[["/"], "Search"],
		[["C"], "New task"],
		...SECTIONS.map((s) => [["G", s.shortcut.toUpperCase()], `Go to ${s.label}`]),
		[[MOD, "B"], "Show or hide the sidebar"],
		[["?"], "This list"],
		[["Esc"], "Close a dialog or panel"]
	];
	function ShortcutsDialog({ open, onOpenChange }) {
		return (0, import_jsx_runtime.jsx)(Dialog, {
			open,
			onOpenChange,
			children: (0, import_jsx_runtime.jsxs)(DialogContent, {
				className: "sm:max-w-md",
				children: [(0, import_jsx_runtime.jsxs)(DialogHeader, { children: [(0, import_jsx_runtime.jsx)(DialogTitle, { children: "Keyboard shortcuts" }), (0, import_jsx_runtime.jsx)(DialogDescription, { children: "Single-key shortcuts work anywhere outside a text field." })] }), (0, import_jsx_runtime.jsx)("dl", {
					className: "grid gap-px text-[13px]",
					children: SHORTCUTS.map(([keys, what]) => (0, import_jsx_runtime.jsxs)("div", {
						className: "flex items-center justify-between gap-4 border-b border-border/60 py-2 last:border-0",
						children: [(0, import_jsx_runtime.jsx)("dt", {
							className: "text-muted-foreground",
							children: what
						}), (0, import_jsx_runtime.jsx)("dd", {
							className: "flex items-center gap-1",
							children: keys.map((k, i) => (0, import_jsx_runtime.jsxs)("span", {
								className: "contents",
								children: [i > 0 && keys[0] === "G" && (0, import_jsx_runtime.jsx)("span", {
									className: "text-[11px] text-muted-foreground",
									children: "then"
								}), (0, import_jsx_runtime.jsx)(Kbd, { children: k })]
							}, k))
						})]
					}, what))
				})]
			})
		});
	}
	function useShortcuts({ palette, create, help }) {
		const { go } = useDesk();
		const leader = (0, import__desk_react.useRef)(0);
		(0, import__desk_react.useEffect)(() => {
			const onKey = (e) => {
				if (e.key.toLowerCase() === "k" && (e.metaKey || e.ctrlKey)) {
					e.preventDefault();
					palette();
					return;
				}
				if (e.metaKey || e.ctrlKey || e.altKey || e.defaultPrevented) return;
				if (e.target.closest?.("input, textarea, select, [contenteditable=true], [role=dialog], [role=alertdialog], [role=menu], [role=listbox]")) return;
				const k = e.key.toLowerCase();
				if (Date.now() - leader.current < 1200) {
					leader.current = 0;
					const s = SECTIONS.find((x) => x.shortcut === k);
					if (s) {
						e.preventDefault();
						go(s.home);
					}
					return;
				}
				if (k === "g") {
					leader.current = Date.now();
					return;
				}
				if (k === "/") {
					e.preventDefault();
					palette();
				} else if (k === "c") {
					e.preventDefault();
					create();
				} else if (e.key === "?") {
					e.preventDefault();
					help();
				}
			};
			addEventListener("keydown", onKey);
			return () => removeEventListener("keydown", onKey);
		}, [
			go,
			palette,
			create,
			help
		]);
	}
	function TopBar({ t, onSearch }) {
		const { route, data, go } = useDesk();
		const section = sectionOf(route.page);
		const project = route.page === "project" ? data?.portfolio?.find((u) => u.key === route.key)?.name ?? route.key : null;
		const here = project ?? (route.page === section.home ? section.label : PAGE_LABEL[route.page]);
		const crumb = section.key !== "home" && (route.page !== section.home || project);
		return (0, import_jsx_runtime.jsxs)("header", {
			className: "sticky top-0 z-20 flex min-h-14 items-center gap-2 border-b bg-background/85 px-3 pt-[env(safe-area-inset-top)] backdrop-blur-xl md:px-6",
			children: [
				(0, import_jsx_runtime.jsx)(SidebarTrigger, { className: "size-10 rounded-lg text-muted-foreground lg:hidden" }),
				(0, import_jsx_runtime.jsxs)("nav", {
					"aria-label": "Breadcrumb",
					className: "flex min-w-0 items-center gap-1.5 text-[13px]",
					children: [crumb && (0, import_jsx_runtime.jsxs)(import_jsx_runtime.Fragment, { children: [(0, import_jsx_runtime.jsx)("button", {
						className: "inline-flex min-h-7 items-center text-muted-foreground transition-colors hover:text-foreground max-sm:hidden",
						onClick: () => go(section.home),
						children: section.label
					}), (0, import_jsx_runtime.jsx)(ChevronRight, { className: "size-3.5 text-muted-foreground/50 max-sm:hidden" })] }), (0, import_jsx_runtime.jsx)("span", {
						className: "truncate font-medium",
						"aria-current": "page",
						children: here
					})]
				}),
				(0, import_jsx_runtime.jsxs)("div", {
					className: "ml-auto flex items-center gap-0.5",
					children: [
						(0, import_jsx_runtime.jsx)(Freshness, {}),
						(0, import_jsx_runtime.jsx)("span", {
							className: "mx-1 h-4 w-px bg-border max-sm:hidden",
							"aria-hidden": true
						}),
						(0, import_jsx_runtime.jsxs)("button", {
							onClick: onSearch,
							"aria-label": "Search or instruct the CEO",
							className: "hidden h-10 min-w-[220px] items-center gap-2 rounded-lg border bg-card px-3 text-[13px] text-muted-foreground shadow-xs transition-colors hover:border-foreground/20 hover:text-foreground lg:flex",
							children: [
								(0, import_jsx_runtime.jsx)(Search, { className: "size-3.5" }),
								(0, import_jsx_runtime.jsx)("span", {
									className: "flex-1 text-left",
									children: "Search or command"
								}),
								(0, import_jsx_runtime.jsxs)(Kbd, {
									className: "h-5 text-[10px]",
									children: [MOD, " K"]
								})
							]
						}),
						(0, import_jsx_runtime.jsx)("button", {
							onClick: onSearch,
							"aria-label": "Search or instruct the CEO",
							className: "grid size-10 place-items-center rounded-lg text-muted-foreground transition-colors duration-150 hover:bg-muted hover:text-foreground lg:hidden",
							children: (0, import_jsx_runtime.jsx)(Search, { className: "size-4" })
						}),
						(0, import_jsx_runtime.jsx)(ThemeToggle, { t })
					]
				})
			]
		});
	}
	function Shell({ t }) {
		const { route, data, composing, compose, seed } = useDesk();
		const [palette, setPalette] = (0, import__desk_react.useState)(false);
		const [help, setHelp] = (0, import__desk_react.useState)(false);
		const togglePalette = () => setPalette((o) => !o);
		const create = () => {
			if (data) compose(true);
		};
		useShortcuts({
			palette: togglePalette,
			create,
			help: () => setHelp(true)
		});
		return (0, import_jsx_runtime.jsxs)(SidebarProvider, { children: [
			(0, import_jsx_runtime.jsx)(AppSidebar, { onCreate: create }),
			(0, import_jsx_runtime.jsxs)(SidebarInset, {
				className: "min-w-0",
				children: [(0, import_jsx_runtime.jsx)(TopBar, {
					t,
					onSearch: () => setPalette(true)
				}), (0, import_jsx_runtime.jsxs)("div", {
					className: "desk-main mx-auto grid w-full gap-6 px-4 pt-5 pb-[calc(5.5rem+env(safe-area-inset-bottom))] sm:px-6 md:px-8 md:pt-8 lg:pb-14",
					children: [
						(0, import_jsx_runtime.jsx)(SectionTabs, {}),
						(0, import_jsx_runtime.jsx)(Banners, {}),
						(0, import_jsx_runtime.jsx)(ErrorBoundary, {
							label: "This page",
							resetKey: JSON.stringify(route),
							children: (0, import_jsx_runtime.jsx)("div", {
								className: "desk-enter grid min-w-0 gap-8",
								children: (0, import_jsx_runtime.jsx)(Main, {})
							}, `${route.page}/${route.key ?? ""}`)
						})
					]
				})]
			}),
			(0, import_jsx_runtime.jsx)(MobileNav, {}),
			(0, import_jsx_runtime.jsx)(DetailSheet, {}),
			(0, import_jsx_runtime.jsx)(CommandPalette, {
				open: palette,
				setOpen: setPalette,
				onCreate: create,
				onShortcuts: () => setHelp(true),
				t
			}),
			data && (0, import_jsx_runtime.jsx)(CreateTask, {
				open: composing,
				onOpenChange: (o) => compose(o)
			}, seed.key),
			(0, import_jsx_runtime.jsx)(ShortcutsDialog, {
				open: help,
				onOpenChange: setHelp
			})
		] });
	}
	function LoadingPage() {
		const rows = (n) => Array.from({ length: n }, (_, i) => (0, import_jsx_runtime.jsxs)("div", {
			className: "flex items-start gap-3 px-4 py-3.5",
			children: [(0, import_jsx_runtime.jsx)(Skeleton, { className: "mt-1 size-2 rounded-full" }), (0, import_jsx_runtime.jsxs)("div", {
				className: "grid flex-1 gap-2",
				children: [(0, import_jsx_runtime.jsx)(Skeleton, { className: "h-3.5 w-3/5" }), (0, import_jsx_runtime.jsx)(Skeleton, { className: "h-3 w-2/5" })]
			})]
		}, i));
		return (0, import_jsx_runtime.jsxs)("div", {
			className: "grid min-w-0 grid-cols-1 gap-6 lg:gap-8",
			"aria-busy": "true",
			"aria-label": "Loading company data",
			children: [
				(0, import_jsx_runtime.jsxs)("div", {
					className: "flex flex-wrap items-end justify-between gap-x-8 gap-y-4",
					children: [(0, import_jsx_runtime.jsxs)("div", {
						className: "grid min-w-0 gap-2.5",
						children: [
							(0, import_jsx_runtime.jsx)(Skeleton, { className: "h-3 w-32" }),
							(0, import_jsx_runtime.jsx)(Skeleton, { className: "h-9 w-80 max-w-[85vw]" }),
							(0, import_jsx_runtime.jsx)(Skeleton, { className: "h-4 w-[28rem] max-w-[85vw]" }),
							(0, import_jsx_runtime.jsx)(Skeleton, { className: "h-4 w-60 sm:hidden" }),
							(0, import_jsx_runtime.jsx)(Skeleton, { className: "h-3.5 w-72 max-w-[75vw]" })
						]
					}), (0, import_jsx_runtime.jsxs)("div", {
						className: "flex gap-2",
						children: [(0, import_jsx_runtime.jsx)(Skeleton, { className: "h-10 w-32 rounded-md" }), (0, import_jsx_runtime.jsx)(Skeleton, { className: "h-10 w-28 rounded-md" })]
					})]
				}),
				(0, import_jsx_runtime.jsx)("div", {
					className: "grid grid-cols-2 gap-px overflow-hidden rounded-xl border bg-border lg:grid-cols-4",
					children: Array.from({ length: 4 }, (_, i) => (0, import_jsx_runtime.jsxs)("div", {
						className: "grid gap-2 bg-card px-5 py-4",
						children: [
							(0, import_jsx_runtime.jsx)(Skeleton, { className: "h-2.5 w-20" }),
							(0, import_jsx_runtime.jsx)(Skeleton, { className: "h-7 w-12" }),
							(0, import_jsx_runtime.jsx)(Skeleton, { className: "h-2.5 w-24" })
						]
					}, i))
				}),
				(0, import_jsx_runtime.jsxs)("div", {
					className: "grid min-w-0 gap-8 xl:grid-cols-[minmax(0,1fr)_minmax(320px,380px)]",
					children: [(0, import_jsx_runtime.jsxs)("div", {
						className: "grid content-start gap-2.5",
						children: [(0, import_jsx_runtime.jsx)(Skeleton, { className: "h-3.5 w-28" }), (0, import_jsx_runtime.jsx)("div", {
							className: "panel divide-y divide-border/70",
							children: rows(5)
						})]
					}), (0, import_jsx_runtime.jsxs)("div", {
						className: "grid content-start gap-2.5 max-xl:hidden",
						children: [(0, import_jsx_runtime.jsx)(Skeleton, { className: "h-3.5 w-20" }), (0, import_jsx_runtime.jsx)("div", {
							className: "panel divide-y divide-border/70",
							children: rows(4)
						})]
					})]
				})
			]
		});
	}
	function App() {
		const t = useTheme();
		return (0, import_jsx_runtime.jsxs)(TooltipProvider, {
			delayDuration: 300,
			children: [(0, import_jsx_runtime.jsx)(ErrorBoundary, {
				label: "The Founder Desk",
				children: (0, import_jsx_runtime.jsx)(DeskProvider, { children: (0, import_jsx_runtime.jsx)(Shell, { t }) })
			}), (0, import_jsx_runtime.jsx)(Toaster, {
				position: "bottom-right",
				theme: t.resolved,
				mobileOffset: { bottom: 72 }
			})]
		});
	}
	// src/main.tsx
	applyTheme(storedTheme());
	(0, import_client.createRoot)(document.getElementById("root")).render((0, import_jsx_runtime.jsx)(import__desk_react.StrictMode, { children: (0, import_jsx_runtime.jsx)(App, {}) }));
})();
